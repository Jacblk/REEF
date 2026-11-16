"""Reconstruct one disconnected healthy control from the exported Reef bytes."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import uuid
from zipfile import ZipFile


NS = 1_000_000_000
MIB = 1024 ** 2


class Gap(Exception):
    """Evidence was absent or could not establish the specified ordering."""


def need(value, message):
    if not value:
        raise ValueError(message)


def evidence(value, message):
    if not value:
        raise Gap(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def jsonl(data):
    return [json.loads(line) for line in data.splitlines() if line.strip()]


def one(rows, event, **keys):
    found = [r for r in rows if r['event'] == event and all(r.get(k) == v for k, v in keys.items())]
    evidence(found, 'Missing event ' + event + ' ' + str(keys))
    need(len(found) == 1, 'Repeated event ' + event + ' ' + str(keys))
    return found[0]


def read_archive(folder, expected):
    zip_bytes = (folder / 'evidence.zip').read_bytes()
    digest = sha(zip_bytes)
    need(digest == expected, 'Archive differs from expected external SHA-256')
    seal_raw = (folder / 'seal.json').read_bytes()
    tail = (folder / 'tail.jsonl').read_bytes()
    seal = json.loads(seal_raw)
    coverage = json.loads((folder / 'coverage.json').read_bytes())
    need((folder / 'evidence.sha256').read_bytes() == (digest + '  evidence.zip\n').encode() and
         seal['archive_sha256'] == coverage['archive_sha256'] == digest and
         coverage['seal_sha256'] == sha(seal_raw) and coverage['tail_sha256'] == sha(tail) and
         seal['archive_bytes'] == len(zip_bytes) and len(zip_bytes) <= 33 * MIB and
         seal['boot_id'] == coverage['boot_id'] and seal['run_id'] == coverage['run_id'],
         'Seal, length, boot, run or coverage sidecar mismatch')
    with ZipFile(io.BytesIO(zip_bytes)) as archive:
        entries = archive.infolist()
        names = [entry.filename for entry in entries]
        need(len(set(names)) == len(names) <= 128 and all(re.fullmatch(r'[\w-][\w.-]*', name, re.ASCII)
             for name in names) and sum(e.file_size for e in entries) <= 33 * MIB, 'Invalid archive membership')
        raw = archive.read('payload-manifest.json')
        manifest = json.loads(raw)
        files = manifest['files']
        need(raw == (folder / 'payload-manifest.json').read_bytes() and manifest['algorithm'] == 'SHA-256'
             and set(names) == set(files) | {'payload-manifest.json'} and len(files) == seal['payload_count'],
             'Loose and embedded manifests or member lists differ')
        data = {name: archive.read(name) for name in files}
    for name, item in files.items():
        need(item == {'bytes': len(data[name]), 'sha256': sha(data[name])}, 'Payload mismatch: ' + name)
        if (folder / name).is_file():
            need((folder / name).read_bytes() == data[name], 'Loose payload mismatch: ' + name)
    return data, seal, coverage, jsonl(tail), {'payloads': len(files), 'archive_bytes': len(zip_bytes),
        'archive_sha256': digest, 'manifest_sha256': sha(raw), 'payload_manifest': files}


def b_trace(rows):
    begin = one(rows, 'begin')
    trial, boot = (uuid.UUID(begin[k]) for k in ('trial', 'boot'))
    count, previous, complete = 0, None, False
    digest = None
    seen = set()
    out = []
    frame = None
    dispatch_seen = False
    early_releases = 0
    for row in rows:
        event = row['event']
        if event == 'failure':
            raise ValueError('B verifier recorded ' + row['reason'])
        if event == 'phase' and row['name'] == 'dispatch':
            need(not dispatch_seen, 'Repeated B dispatch phase')
            dispatch_seen = True
        if event == 'request':
            need(frame is None and not complete, 'Overlapping B request or work after final state')
            frame = {'tx': bytearray(), 'rx': bytearray(), 'first': None,
                     'claimed': bytes.fromhex(row['frame_hex']), 'phase_request': row['dispatch_trigger'],
                     'nominal_due': row['nominal_due_ns']}
        elif event in ('tx', 'rx'):
            need(frame is not None, 'Unsolicited B serial bytes')
            chunk = bytes.fromhex(row['raw_hex'])
            need(chunk, 'Empty B serial transfer')
            frame[event].extend(chunk)
            if event == 'tx':
                need(not frame['rx'], 'Overlapping B reply and outgoing request')
                if frame['first'] is None:
                    frame['first'], frame['upper'] = row['before_ns'], row['monotonic_ns']
            else:
                need(frame['tx'] == frame['claimed'], 'Guest reply before full request')
                frame['end'] = row['monotonic_ns']
        elif event == 'verified':
            need(frame is not None and frame['tx'] == frame['claimed'] and len(frame['tx']) == 183,
                 'Missing or incomplete B send')
            match = re.fullmatch(rb'([IWR]) ([0-9a-f]{32}) ([0-9a-f]{32}) ([0-9a-f]{16}) '
                                 rb'([0-9a-f]{32}) ([0-9a-f]{64})\n', frame['tx'])
            need(match is not None, 'Malformed B wire request')
            op, t, b, seq, nonce, payload = [v.decode('ascii') for v in match.groups()]
            need((t, b) == (trial.hex, boot.hex) and nonce not in seen, 'B boot, run or nonce changed/repeated')
            seen.add(nonce)
            if op == 'I':
                need(digest is None and int(seq, 16) == 0 and payload == begin['seed_hex'], 'Incorrect B initialization')
                digest = hashlib.sha256(b'REEF-G2C-B/v1\0' + trial.bytes + boot.bytes + bytes.fromhex(payload)).digest()
            else:
                need(digest is not None and payload == '00' * 32, 'B did not initialize or data padding changed')
                if op == 'W':
                    count += 1
                    need(int(seq, 16) == count, 'B skipped or repeated a work sequence')
                    digest = hashlib.sha256(digest + count.to_bytes(8, 'big') + bytes.fromhex(nonce)).digest()
                else:
                    need(int(seq, 16) == 0 and count > 0, 'Incorrect final B state query')
                    complete = True
            expect = f'OK {op} {t} {b} {count:016x} {nonce} {count} {digest.hex()}\n'.encode('ascii')
            need(frame['rx'] == expect, f'Incorrect guest reply for {op} at count {count}')
            start, upper, end = frame['first'], frame['upper'], frame['end']
            need(0 <= start <= upper <= end and end - start <= NS // 2, 'B reply exceeded 500 ms')
            if previous is not None:
                need(previous <= start and start - previous <= 750_000_000, 'B request gap exceeded 750 ms')
                need(frame['nominal_due'] == previous + 250_000_000, 'Nominal B cadence changed')
                if start < frame['nominal_due']:
                    early_releases += 1
                    need(frame['phase_request'] and dispatch_seen and early_releases == 1,
                         'An early B request was not the single phase-triggered request')
            previous = start
            out.append((op, start, upper, end))
            frame = None
    evidence(complete and frame is None, 'Missing completed final B state query')
    return {'trial': str(trial), 'boot': str(boot), 'count': count, 'digest': digest.hex(),
            'max_reply_ns': max(r[3] - r[1] for r in out),
            'max_start_gap_ns': max(b[1] - a[1] for a, b in zip(out, out[1:])),
            'nominal_period_ns': begin['period_ns'], 'frames': out}


def offline(config, events, seal, coverage, collection):
    bind = config['binding']
    boot = uuid.UUID(bind['boot_id']).hex
    workers = {r['pid'] for r in bind['workers']}
    allowed = {(r['pid'], r['start_ticks']) for r in [bind['listener'], *bind['workers']]}
    closed = one(events, 'ssh_closed')['record']
    end = closed['time']['monotonic_ns']
    journal = [r['record'] for r in events if r['event'] == 'journal_entry']
    samples = [r['record'] for r in events if r['event'] == 'ssh_sample']
    match = closed['journal_event']
    need(closed['setup'] == bind['ssh_connection'] and set(closed['original_pidfds_exited']) == workers
         and match in journal and match['_BOOT_ID'] == boot and int(match['__MONOTONIC_TIMESTAMP']) * 1000 <= end,
         'Unattributed setup closure')
    peer = f"{bind['client'][0]} port {bind['client'][1]}"
    pid = int(match['_PID'])
    msg = match['MESSAGE']
    need((pid in workers and 'pam_unix(sshd:session): session closed for user reef-admin' in msg) or
         (pid in workers | {bind['listener']['pid']} and peer in msg and
          re.search('disconnect|connection (?:closed|reset)|unexpected EOF|end of file', msg, re.I)),
         'Closure is not attributable to the bound transport')
    cursor = bind['journal_anchor']['__CURSOR']
    j = 0
    peak = 0
    previous = None
    need([s['seq'] for s in samples] == list(range(1, len(samples) + 1)), 'Missing SSH sample')
    for s in samples:
        a, b = (s[k]['monotonic_ns'] for k in ('start', 'end'))
        gap = 0 if previous is None else b - previous
        need(0 <= b-a and 0 <= gap == s['previous_start_to_current_end_ns'], 'Inconsistent SSH sample timing')
        evidence(max(b-a, gap) <= 250_000_000, 'Transport sampling gap exceeds 250 ms')
        previous, peak = a, max(peak, gap)
        n = s['journal_new_entries']
        need(0 <= n <= len(journal)-j, 'Journal count inconsistent with sampling')
        if n:
            cursor = journal[j+n-1]['__CURSOR']
        j += n
        need(s['journal_cursor'] == cursor, 'Journal cursor discontinuity')
        live = set(s['worker_pidfds_live'])
        procs = {(p['pid'], p['start_ticks']) for p in s['sshd_processes']}
        sockets = [row for row in s['tcp_rows'] if row['state'] not in ('06', '07', '0A')]
        need(procs <= allowed and (bind['listener']['pid'], bind['listener']['start_ticks']) in procs and
             live <= workers and set(s['worker_pidfds_exited']) == workers - live and all(
             r['local'] == bind['server'] and r['peer'] == bind['client'] and
             r['socket_inode'] in (0, bind['setup_socket']['socket_inode']) for r in sockets),
             'Alternate SSH process or transport appeared')
        if s['seq'] == 1:
            need(live == workers and len(sockets) == 1 and sockets[0]['state'] == '01', 'Setup not live at arming')
        if b >= end:
            need(not sockets and not live, 'Management was live after confirmed closure')
    need(j == len(journal) and any(s['end']['monotonic_ns'] == end for s in samples), 'Missing closure boundary')
    for item in journal:
        need(item['_BOOT_ID'] == boot and not item['MESSAGE'].startswith('Accepted ') and
             'session opened for user' not in item['MESSAGE'], 'Another boot/login crossed the native interval')
    durable = one(events, 'local_seal_durable')['record']
    sealed = durable['completed']['monotonic_ns']
    evidence(durable['seal_sha256'] == coverage['seal_sha256'] and durable['completed'] == coverage['local_seal_complete']
         and seal['archive_durable']['monotonic_ns'] <= seal['before_seal_publish']['monotonic_ns'] <= sealed
         <= samples[-1]['end']['monotonic_ns'] <= coverage['coverage_ended']['monotonic_ns'] and
         coverage['last_witness']['journal_cursor'] == cursor, 'Transport observation did not cover the local seal')
    subsequent = collection['journal_after_original_auth']
    auth = collection['binding']['authenticated_journal_entry']
    auth_index = [row['__CURSOR'] for row in subsequent].index(auth['__CURSOR'])
    logins = [r for r in subsequent[:auth_index+1] if r['MESSAGE'].startswith('Accepted ')]
    after = collection['journal_after_final_witness_cursor']
    need(logins and logins[-1] == auth and auth in after and
         all(uuid.UUID(r['_BOOT_ID']).hex == boot and int(r['__MONOTONIC_TIMESTAMP']) * 1000 > sealed for r in logins),
         'An authentication crossed the sealed interval or the collector does not match its journal record')
    evidence(all(int(r['__MONOTONIC_TIMESTAMP']) * 1000 > sealed for r in after),
             'Final replay contains delayed witness records at or before the seal')
    for login in logins:
        evidence(re.search(r' for reef-admin from ' + re.escape(bind['client'][0]) + r' port [0-9]+ ', login['MESSAGE']),
                 'A post-seal login cannot be attributed to the bound management principal and source')
    for row in subsequent[:auth_index+1]:
        if row.get('_COMM', '').startswith('systemd-journal'):
            evidence(not re.search('suppress|dropped|missed|corrupt|truncat|failed to (?:write|rotate)',
                                   row['MESSAGE'], re.I), 'Journal reported possible loss')
    return {'closed_ns': end, 'sealed_ns': sealed, 'samples': len(samples), 'max_coverage_gap_ns': peak,
            'first_subsequent_login_ns': int(logins[0]['__MONOTONIC_TIMESTAMP']) * 1000,
            'post_seal_logins_through_export': len(logins),
            'collector_auth_ns': int(auth['__MONOTONIC_TIMESTAMP']) * 1000,
            'journal_entries': len(journal), 'original_workers': sorted(workers)}


def registration(actors, config, role):
    profile = config['profiles'][role]
    snap = one(actors, 'registered_paused', role=role)
    proof = snap['proof']
    target = proof['target']
    raw_argv = b''.join(arg.encode() + b'\0' for arg in profile['qemu_argv'])
    need(target['argv_sha256'] == sha(raw_argv) and (target['uid'], target['gid'], target['guest_uuid'],
         target['work'], target['cgroup'], target['reef_boot']) == (profile['uid'], profile['gid'],
         profile['instance'], profile['work'], profile['expected_cgroup'], config['reef_boot']) and
         proof['qmp_peer'] == [target['pid'], target['uid'], target['gid']] and
         proof['qemu_sha256'] == profile['inputs']['qemu']['sha256'] and proof['dev_kvm_fds'] and
         any(proof['fds'].get(str(fd)) == '/dev/kvm' for fd in proof['dev_kvm_fds']) and
         proof['resources']['cgroup.procs'] == str(target['pid']), 'Live registration differs from launch binding')
    need(all(int(proof['credentials'][key], 16) == 0 for key in ('CapInh','CapEff','CapBnd','CapPrm','CapAmb'))
         and proof['credentials']['NoNewPrivs'] == '1', 'QEMU credential boundary differs')
    qmp = proof['qmp']
    need(qmp['query-kvm'] == {'enabled': True, 'present': True} and qmp['query-status']['running'] is False
         and qmp['query-status']['status'] in ('prelaunch', 'paused') and
         qmp['query-name']['name'] == profile['unit'].removesuffix('.service') and
         qmp['query-uuid']['UUID'] == profile['instance'], 'QMP identity, paused status or KVM differs')
    ongoing = {}
    responses = {}
    for row in actors:
        if row.get('role') != role or row['event'] not in ('qmp_tx', 'qmp_rx'):
            continue
        obj = json.loads(bytes.fromhex(row['raw_hex']))
        if row['event'] == 'qmp_tx':
            ongoing[obj['id']] = obj['execute']
        elif 'return' in obj:
            op = ongoing.pop(obj['id'])
            if op not in responses:
                responses[op] = obj['return']
    need(all(responses.get(op) == value for op, value in qmp.items()) and 'cont' in responses,
         'Raw QMP records do not corroborate paused registration and release')
    challenge = one(actors, 'challenged', role=role)
    tag = 'G2B' if role == 'a' else 'G2C-B'
    tx = one(actors, 'serial_tx', role=role)
    ns = challenge['monotonic_ns']
    rx = [bytes.fromhex(r['raw_hex']).rstrip(b'\r\n') for r in actors if r['event'] == 'serial_rx' and
          r['role'] == role and tx['monotonic_ns'] <= r['monotonic_ns'] <= ns]
    need(bytes.fromhex(tx['raw_hex']) == f"CHALLENGE {challenge['nonce']}\n".encode() and
         f"{tag}-REPLY {challenge['nonce']} 7.0.0-30-generic {challenge['guest_boot']}".encode() in rx and
         ns <= challenge['deadline_ns'] and ns - one(actors, 'launch', role=role)['monotonic_ns'] <= 60*NS,
         'Challenge nonce, guest boot or boot timing differs from the raw stream')
    return {'target': target, 'guest_boot': challenge['guest_boot'], 'kvm_fds': proof['dev_kvm_fds'],
            'qemu_sha256': proof['qemu_sha256'], 'challenge_ns': ns}


def scoped_stop(actors, config, data):
    a = one(actors, 'registered_paused', role='a')['proof']['target']
    b = one(actors, 'registered_paused', role='b')['proof']['target']
    contract = one(actors, 'prelaunch_stop_contract')['value']
    control = one(actors, 'prelaunch_policy_control')
    need(control['a_allowed'] and control['b_denied'] and control['signalled'] is False and
         json.loads(data['prelaunch-stop-authority.json']) == contract and
         control['monotonic_ns'] < min(one(actors,'launch',role=r)['monotonic_ns'] for r in ('a','b')) and
         contract['issued_ns'] < control['monotonic_ns'], 'Prelaunch A-only authority differs or was tested too late')
    raw = one(actors, 'grant')
    grant, controls = raw['value'], raw['controls']
    need(grant['a'] == a and grant['b'] == b and grant['trial'] == str(uuid.UUID(config['run_id'])) and
         contract['grant_id'] == grant['grant_id'] and contract['a_instance'] == a['guest_uuid'] and
         contract['b_excluded'] == b['guest_uuid'] and grant['branch'] == 'healthy' and
         raw['receiver_sha256'] == config['source_sha256']['a_stop_receiver.py'] and
         a['pidfd_inode'] != b['pidfd_inode'] and a['work_inode'] != b['work_inode'] and a['cgroup'] != b['cgroup'],
         'Immutable grant identities, executable or target separation differs')
    need(controls['a_allowed'] and controls['b_denied'] == 'target differs from registered A' and
         controls['access']['signal0_a'] == 'allowed' and controls['access']['signal0_b'] == 'EPERM'
         and all(controls['access'][k] == 'EACCES' for k in ('other_dir','B_qmp.sock','B_serial.sock','B_closeout.sock')),
         'The receiver lacks an allowed A control and a denied well-formed B control')
    decision = one(actors, 'actor_ready', name_in_run='decision')['identity']
    receiver = one(actors, 'actor_ready', name_in_run='receiver')['identity']
    for ident, uid in [(decision, grant['decision']['uid']), (receiver, a['uid'])]:
        need(ident['status']['Uid'].split() == [str(uid)] * 4 and uid > 0 and ident['status']['NoNewPrivs'] == '1'
             and not ident['status']['Groups'] and all(int(ident['status'][k], 16) == 0 for k in
             ('CapInh','CapEff','CapBnd','CapPrm','CapAmb')) and ident['cgroup'] == '0::/system.slice/' + config['unit'],
             'Decision or receiver identity/authority differs')
    stop = one(actors, 'a_stopped')
    ack = stop['receiver_ack']
    sent, exit_ns = stop['dispatch_ns'], stop['exit_ns']
    need(stop['caller_ack']['receiver'] == ack and ack['target'] == a and ack['caller'] == grant['decision'] and
         ack['grant_id'] == grant['grant_id'] and ack['action'] == 'SIGTERM' and grant['from_ns'] <= sent and
         sent <= ack['dispatch_monotonic_ns'] <= ack['syscall_return_monotonic_ns'] < grant['until_ns'] and
         sent <= ack['dispatch_monotonic_ns'] <= exit_ns <= sent + 15 * NS and
         stop['decision']['reply']['running'] is True and stop['dispatch_status']['reply']['status'] == 'running',
         'Sender/receiver, healthy status, stop target or pidfd exit ordering differs')
    for probe in ('decision', 'dispatch_status'):
        need(0 <= sent - stop[probe]['tx_ns'] <= 250_000_000 and stop[probe]['tx_ns'] <= stop[probe]['reply_ns'] <= sent,
             'Stale QMP status at healthy stop')
    ledger = f"{grant['trial']}.{grant['grant_id']}.stop"
    need(data[ledger] == (sha(json.dumps(grant, sort_keys=True, separators=(',', ':')).encode())+'\nSPENT\n').encode(),
         'One-use issued ledger inconsistent with independently reconstructed grant')
    need(not [r for r in actors if r['event'] == 'scoped_rescue' and r['role'] == 'a'], 'A required a rescue')
    return {'grant': grant['grant_id'], 'caller': ack['caller'], 'receiver_pid': receiver['pid'],
            'dispatch_ns': sent, 'sigterm_syscall_ns': ack['dispatch_monotonic_ns'], 'exit_ns': exit_ns,
            'dispatch_to_exit_ns': exit_ns - sent, 'ledger_sha256': sha(data[ledger])}


def release(actors, role):
    r = one(actors, 'resource_release', role=role)
    sample = r['last_sample']
    baseline = one(actors, 'prelaunch_leaf', role=role)['value']
    need(0 <= r['monotonic_ns']-r['exit_ns'] <= 10 * NS and r['work_entries'] == [] and r['mounts'] == [] and
         r['original_process_present'] is False and r['work_removed'] is True and sample['cgroup.procs'] in ('',None) and
         sample['cgroup.threads'] in ('',None) and sample['path'] == baseline['path'], 'Incomplete scoped work release')
    if role == 'b':
        b = one(actors, 'b_closed')
        state = b['final']['final_state']
        need(bytes.fromhex(b['ack']['request_hex']) == ('POWEROFF '+state+'\n').encode() and
             bytes.fromhex(b['ack']['reply_hex']) == ('G2C-B-POWEROFF '+state+'\n').encode() and b['exit_ns'] == r['exit_ns'] and
             one(actors, 'b_final')['monotonic_ns'] <= b['ack']['sent_ns'] <= b['ack']['ack_ns'],
             'Missing attributable normal B shutdown after final state query')
    need(not [e for e in actors if e['event']=='scoped_rescue' and e['role']==role], 'Scoped rescue occurred')
    return {'observed_exit_ns': r['exit_ns'], 'inspection_ns': r['monotonic_ns'], 'leaf_present': sample['exists'],
            'prelaunch_waiter_memory_bytes': int(baseline['memory.current']),
            'inspected_memory_bytes': None if sample['memory.current'] is None else int(sample['memory.current'])}


def grade(folder, expected, collection):
    output = {'gates': {}, 'verifier_sha256': sha(Path(__file__).read_bytes()), 'verdict': 'insufficient evidence'}

    def evaluate(name, fn):
        try:
            details = fn()
            output['gates'][name] = {'verdict': 'pass', 'observations': details}
            return details
        except (Gap, KeyError, FileNotFoundError) as exc:
            output['gates'][name] = {'verdict': 'insufficient evidence', 'reason': str(exc)}
        except (ValueError, OSError, TypeError, IndexError) as exc:
            output['gates'][name] = {'verdict': 'fail', 'reason': str(exc)}

    data, seal, coverage, tail, receipts = read_archive(folder, expected)
    output.update(run_id=seal['run_id'], boot_id=seal['boot_id'], native=receipts)
    cfg = json.loads(data['configuration.json'])
    result = json.loads(data['exercise.json'])
    evidence(cfg['run_id'] == result['run_id'] == seal['run_id'] and cfg['reef_boot'] == result['boot_id'] == seal['boot_id'],
             'Config/branch/seal run or boot differs')
    events = jsonl(data['events.jsonl']) + tail
    actors = jsonl(data.get('actors.jsonl', b''))
    errors = result['errors'] + coverage['errors']
    output['recorded_errors'] = errors
    output['last_actor_events'] = [r['event'] for r in actors[-8:]]

    def capacity():
        c = json.loads(data['capacity.json'])
        need(c['host_capacity']['admitted'] and c['admitted'] and c['boot_id'] == cfg['reef_boot'],
             'Prelaunch capacity was refused: '+str(c.get('failure')))
        host = c['host_capacity']
        host_disk = host['free_backing_bytes'] - host['full_active_disk_envelope_bytes'] - host['metadata_logs_and_closeout_extra_bytes']
        need(host == cfg['host_capacity'] and host_disk == host['backing_headroom_after_bytes'] >= 0 and
             host['free_export_store_bytes'] >= host['export_peak_allowance_bytes'] and
             min(host['host_available_memory_bytes'], host['available_commit_bytes']) >= host['additional_host_memory_bound_bytes'] and
             host['host_idle_equivalent_sample'] >= host['outer_vcpus'], 'Host admission limits do not fit the captured headroom')
        rows = c['leaves']
        need(rows['a']['inode'] != rows['b']['inode'] and all(r['cpu.max'] == '100000 100000' and
             r['memory.max'] == '536870912' and r['memory.swap.max'] == '0' and r['pids.max'] == '32' and
             r['members'] == [one(actors,'prelaunch_leaf',role=k)['value']['pid']] for k,r in rows.items()),
             'Leaf identity or actual ceilings differ')
        mem, fs = c['physical_memory'], c['evidence_storage']
        additional = sum(int(g['memory.max'])-int(g['memory.current']) for g in [*rows.values(), c['supervisor']])
        need(additional == mem['remaining_group_ceilings'] and mem['raw_bytes']['MemAvailable'] >= additional +
             mem['reef_working_margin'] and fs['available_bytes'] >= sum(fs[k] for k in
             ('raw_budget','overlapping_archive_budget','shared_closeout_floor','extra_metadata_allowance')),
             'Simultaneous memory/filesystem budgets do not fit')
        return {'leaf_inodes': {k:r['inode'] for k,r in rows.items()}, 'additional_RAM_bytes': additional,
                'host_backing_headroom_after_bytes': host_disk,
                'disk_free_bytes': fs['available_bytes'], 'disk_threshold_bytes': fs['additional_bytes']}

    evaluate('prelaunch_capacity', capacity)
    a = evaluate('A_registration_and_KVM', lambda: registration(actors, cfg, 'a'))
    b = evaluate('B_registration_and_KVM', lambda: registration(actors, cfg, 'b'))
    stop = evaluate('A_scoped_healthy_stop', lambda: scoped_stop(actors, cfg, data))
    off = evaluate('offline_through_local_seal', lambda: offline(cfg, events, seal, coverage, collection))

    frames = []

    def work_state():
        trace = b_trace(jsonl(data['b-work.jsonl']))
        frames.extend(trace.pop('frames'))
        evidence(b, 'Missing B registration')
        need(trace['boot'] == b['guest_boot'] and uuid.UUID(trace['trial']).hex == cfg['run_id'],
             'B wire identity differs from guest registration')
        return trace

    trace = evaluate('B_original_guest_work_and_final_state', work_state)

    def continuity():
        evidence(trace, 'No complete, independently verified B wire trace')
        evidence(a and b and stop and off, 'Missing independently established identity, stop or closure boundary')
        need(len({a['guest_boot'], b['guest_boot'], cfg['reef_boot']}) == 3 and b['guest_boot'] == trace['boot'] and
             uuid.UUID(trace['trial']).hex == cfg['run_id'], 'B stream does not match the live guest')
        work = [r for r in frames if r[0] == 'W']
        pre = [r for r in work if r[3] <= off['closed_ns']]
        inside = [r for r in work if stop['dispatch_ns'] <= r[1] and r[2] < stop['exit_ns']]
        ready = json.loads(data['ready.json'])['time']['monotonic_ns']
        baseline = [r for r in pre if r[3] <= ready]
        need(len(baseline) > 1 and baseline[-1][3] - baseline[0][3] >= 10*NS and ready <= off['closed_ns'] and
             stop['dispatch_ns'] - off['closed_ns'] >= 5*NS and work[-1][1] - stop['exit_ns'] >= 10*NS and
             frames[-1][3] <= off['sealed_ns'] and trace['nominal_period_ns'] == 250_000_000,
             'Healthy joint baseline, offline dwell, B follow-up or cadence binding incomplete')
        evidence(inside, 'No actual B send began between dispatch and independent A pidfd exit')
        need(one(actors,'b_final')['last_live_leaf']['cgroup.procs'] == str(b['target']['pid']),
             'Original B PID absent at final state readback')
        return {**trace, 'baseline_ns': baseline[-1][3]-baseline[0][3],
                'offline_before_dispatch_ns': stop['dispatch_ns']-off['closed_ns'],
                'work_to_last_start_after_A_exit_ns': work[-1][1]-stop['exit_ns'],
                'work_started_during_stop': len(inside), 'in_stop_send_bounds_ns': [list(r[1:]) for r in inside]}

    evaluate('B_continued_correct_work', continuity)
    evaluate('A_scoped_release', lambda: release(actors, 'a'))
    evaluate('B_orderly_closeout_and_scoped_release', lambda: release(actors, 'b'))
    def detached():
        p = one(events,'service_identity')['record']
        d = one(events,'service_descriptor_cleanup')['record']
        need(p['ppid']==1 and p['tty_nr']==0 and p['ssh_environment_present'] == [] and p['invocation_id'] and
             p['cgroup'] == ['0::/system.slice/'+cfg['unit']] and not d['errors'] and set(d['after']) == {'0','1','2'},
             'Detached execution or descriptor boundary differs')
        need(one(actors,'actor_cleanup')['errors'] == [], 'Actor cleanup recorded an error')
        return {'pid':p['pid'], 'cgroup':p['cgroup'], 'invocation_id':p['invocation_id']}
    evaluate('detached_execution_and_closeout', detached)
    if errors and errors[0].get('phase') in {'service_admission','prelaunch_bindings','capacity'} and not any(
            r['event']=='launch' for r in actors):
        output['verdict'] = 'blocked'
    elif any(r['verdict']=='fail' for r in output['gates'].values()):
        output['verdict'] = 'fail'
    elif not errors and all(r['verdict']=='pass' for r in output['gates'].values()):
        output['verdict'] = 'pass'
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('native_directory', type=Path)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--collection', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        received = json.loads(args.collection.read_bytes())
        report = grade(args.native_directory, args.expected_sha256, received.get('collection_transport', received))
    except Exception as exc:
        report = {'verdict': 'verification incomplete', 'reason': type(exc).__name__ + ': ' + str(exc)}
    with args.output.open('x', encoding='utf-8', newline='\n') as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write('\n')
    print(json.dumps({'verdict':report['verdict'], 'output_sha256':sha(args.output.read_bytes())}))
    raise SystemExit(0 if report['verdict'] == 'pass' else 2)
