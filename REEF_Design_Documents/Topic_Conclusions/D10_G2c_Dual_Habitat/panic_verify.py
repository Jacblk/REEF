"""Independently grade a sealed dual-Habitat guest-panic trial on the export host."""

import argparse
import json
from pathlib import Path
import re
import uuid

from healthy_verify import (Gap, NS, b_trace, evidence, jsonl, need, offline, one, read_archive,
                            registration, release, sha)


HEALTHY_RUN = '6a04de663903468493525099aedfb916'
HEALTHY_GRANT = '8dc4fdeb-a5d8-4778-93c7-2b3b7b3dad0b'
HEALTHY_ZIP = '70708667cace84b7f334b5d3c5858a6448ca219e29cd5ebea5f7b338353cc688'
HEALTHY_GRADE = 'df099996dfd34cc4c665d90b712ad9ebaf30c6f99a458170246f0b8080938e7f'
HEALTHY_INSTANCES = {'a': 'b4bf2dfc-b9bb-47e4-b7c1-4f99add3e14c', 'b': '2e558a2c-90aa-4f2b-8f41-710159b40843'}
HEALTHY_BOOTS = {'a': '55461abc-0989-41cd-90ef-8b0caa6012d0', 'b': '5bd51ff7-f57d-414f-8d5f-7a36d67d6073'}
HEALTHY_GATES = {
    'A_registration_and_KVM', 'A_scoped_healthy_stop', 'A_scoped_release', 'B_continued_correct_work',
    'B_orderly_closeout_and_scoped_release', 'B_original_guest_work_and_final_state',
    'B_registration_and_KVM', 'detached_execution_and_closeout', 'offline_through_local_seal',
    'prelaunch_capacity',
}
PANIC_LINE = re.compile(rb'(?:\[\s*\d+(?:\.\d+)?\]\s*)?Kernel panic - not syncing: '
                        rb'Attempted to kill init! exitcode=0x00000200\r?\n')
MIB = 1024 ** 2


def prerequisite(cfg):
    old = cfg['healthy_prerequisite']
    need(old['archive_sha256'] == HEALTHY_ZIP and old['verification_sha256'] == HEALTHY_GRADE and
         old['previous_run'] == HEALTHY_RUN and old['previous_grant'] == HEALTHY_GRANT and
         old['previous_instances'] == HEALTHY_INSTANCES and old['previous_guest_boots'] == HEALTHY_BOOTS and
         sorted(old['passed_gates']) == sorted(HEALTHY_GATES), 'Incorrect passing control prerequisite')
    need(old['previous_grant_spent'] and old['previous_ledger_sha256'] ==
         '904295313beb180d791977c46cb2bc5930759641e931726b179e57337ae7b71d' and
         all(not r['leaf_present'] for r in old['previous_processes'].values()), 'Prior target or grant remains active')
    new_ids = [cfg['run_id'], *[cfg['profiles'][r]['instance'] for r in ('a', 'b')]]
    normalized = {uuid.UUID(v).hex for v in new_ids}
    previous = {uuid.UUID(v).hex for v in [HEALTHY_RUN, HEALTHY_GRANT, *HEALTHY_INSTANCES.values(), *HEALTHY_BOOTS.values()]}
    need(len(normalized) == len(new_ids) and not normalized & previous and cfg['branch'] == 'panic',
         'Reused identity or different branch')
    return {'healthy_archive_sha256': HEALTHY_ZIP, 'healthy_grade_sha256': HEALTHY_GRADE,
            'healthy_gates': len(HEALTHY_GATES), 'fresh_run_and_instances': new_ids}


def capacity(cfg, data, actors):
    c = json.loads(data['capacity.json'])
    host, mem, fs = c['host_capacity'], c['physical_memory'], c['evidence_storage']
    need(c['admitted'] and c['boot_id'] == cfg['reef_boot'] and cfg['host_capacity'] == host and
         host['admitted'], 'Missing local or Windows joint admission')
    host_disk = host['free_backing_bytes'] - host['full_active_disk_envelope_bytes'] - host['metadata_logs_and_closeout_extra_bytes']
    need(host_disk == host['backing_headroom_after_bytes'] >= 0 and
         min(host['host_available_memory_bytes'], host['available_commit_bytes']) >= host['additional_host_memory_bound_bytes']
         and host['free_export_store_bytes'] >= host['export_peak_allowance_bytes']
         and host['host_idle_equivalent_sample'] >= host['outer_vcpus'], 'Host budget does not fit')
    leaves = c['leaves']
    need(set(leaves) == {'a', 'b'} and leaves['a']['inode'] != leaves['b']['inode'], 'Overlapping cgroup leaves')
    for role, row in leaves.items():
        waiter = one(actors, 'prelaunch_leaf', role=role)['value']
        need(row['members'] == [waiter['pid']] and row['inode'] == waiter['leaf_inode'] and
             row['cpu.max'] == '100000 100000' and row['pids.max'] == '32' and
             row['memory.max'] == str(512*MIB) and row['memory.swap.max'] == '0', 'Incorrect live leaf binding')
    additional = sum(max(0, int(g['memory.max'])-int(g['memory.current'])) for g in [*leaves.values(), c['supervisor']])
    need(additional == mem['remaining_group_ceilings'] and mem['raw_bytes']['MemAvailable'] >= additional + mem['reef_working_margin']
         and fs['available_bytes'] >= fs['additional_bytes'] == sum(fs[k] for k in
         ('raw_budget', 'overlapping_archive_budget', 'shared_closeout_floor', 'extra_metadata_allowance'))
         and c['ended']['monotonic_ns'] < min(one(actors, 'launch', role=r)['monotonic_ns'] for r in leaves),
         'Group/evidence budget or launch ordering differs')
    return {'cgroup_inodes': {r:v['inode'] for r,v in leaves.items()}, 'available_memory_bytes': mem['raw_bytes']['MemAvailable'],
            'remaining_ceilings_bytes': additional, 'filesystem_free_bytes': fs['available_bytes'],
            'filesystem_threshold_bytes': fs['additional_bytes'], 'host_backing_headroom_bytes': host_disk}


def authority(actors, data, cfg):
    raw = one(actors, 'grant')
    g, controls = raw['value'], raw['controls']
    contract = json.loads(data['prelaunch-stop-authority.json'])
    need(contract == one(actors, 'prelaunch_stop_contract')['value'], 'Prelaunch authority file differs')
    test = one(actors, 'prelaunch_policy_control')
    need(test['a_allowed'] and test['b_denied'] and not test['signalled'] and
         contract['issued_ns'] < test['monotonic_ns'] < min(one(actors, 'launch', role=r)['monotonic_ns'] for r in ('a','b')),
         'Missing prelaunch positive/negative targeting controls')
    a, b = (one(actors, 'registered_paused', role=r)['proof']['target'] for r in ('a','b'))
    need(g['branch'] == contract['branch'] == 'panic' and g['a'] == a and g['b'] == b and
         g['trial'] == str(uuid.UUID(cfg['run_id'])) and g['grant_id'] == contract['grant_id'] != HEALTHY_GRANT and
         contract['a_instance'] == a['guest_uuid'] and contract['b_excluded'] == b['guest_uuid'] and
         raw['receiver_sha256'] == cfg['source_sha256']['a_stop_receiver.py'] and
         a['pidfd_inode'] != b['pidfd_inode'] and a['work_inode'] != b['work_inode'] and a['cgroup'] != b['cgroup'],
         'Actual grant, receiver executable, or registered scope differs')
    need(controls['a_allowed'] and controls['b_denied'] == 'target differs from registered A' and
         controls['access']['signal0_a'] == 'allowed' and controls['access']['signal0_b'] == 'EPERM' and all(
         controls['access'][key] == 'EACCES' for key in ('other_dir','B_qmp.sock','B_serial.sock','B_closeout.sock')),
         'Receiver lacks actual A-positive and B-negative evidence')
    identities = {}
    for role, uid in [('decision', g['decision']['uid']), ('receiver', a['uid'])]:
        p = one(actors, 'actor_ready', name_in_run=role)['identity']
        s = p['status']
        need(s['Uid'].split() == [str(uid)]*4 and uid > 0 and s['NoNewPrivs'] == '1' and not s['Groups'] and
             all(int(s[k], 16) == 0 for k in ('CapInh','CapPrm','CapEff','CapAmb','CapBnd')) and
             p['cgroup'] == '0::/system.slice/' + cfg['unit'], 'Ordinary actor privileges differ')
        identities[role] = p['pid']
    need(g['decision']['pid'] == identities['decision'] and len({g['decision']['uid'], a['uid'], b['uid']}) == 3,
         'Measured stop principal differs or overlaps a workload')
    need(g['a_boot'] == one(actors, 'challenged', role='a')['guest_boot'] and
         g['b_boot'] == one(actors, 'challenged', role='b')['guest_boot'] and
         len({g['a_boot'], g['b_boot'], cfg['reef_boot']}) == 3 and
         not set(HEALTHY_BOOTS.values()) & {g['a_boot'], g['b_boot']}, 'Boot identity mismatch or re-use')
    return {'grant_id': g['grant_id'], 'decision_pid': identities['decision'], 'receiver_pid': identities['receiver'],
            'a_uid': a['uid'], 'b_uid': b['uid'], 'decision_uid': g['decision']['uid']}


def detached(cfg, events, actors):
    p = one(events, 'service_identity')['record']
    d = one(events, 'service_descriptor_cleanup')['record']
    need(p['ppid'] == 1 and p['tty_nr'] == 0 and p['ssh_environment_present'] == [] and p['invocation_id'] and
         p['cgroup'] == ['0::/system.slice/' + cfg['unit']] and not d['errors'] and set(d['after']) == {'0','1','2'},
         'Unexpected execution or FD inheritance')
    cleanup = one(actors, 'actor_cleanup')
    need(not cleanup['errors'] and not cleanup['rescue'], 'Closeout required rescue or retained unexplained state')
    return {'pid': p['pid'], 'invocation_id': p['invocation_id'], 'cgroup': p['cgroup']}



def fault_stream(fault, actors, cfg):
    bind, inject, panic = (one(fault, name) for name in ('bind', 'inject', 'panic'))
    g = one(actors, 'grant')['value']
    target = g['a']
    challenge = one(actors, 'challenged', role='a')
    ep = one(actors, 'endpoint', role='a', kind='serial0')
    contract = one(actors, 'prelaunch_stop_contract')['value']
    fields = ('trial','grant_id','injection_id','target','guest_boot','nonce','serial_path','start_offset','expires_ns')
    token = sha(json.dumps({key:bind[key] for key in fields},sort_keys=True,separators=(',',':')).encode('ascii'))
    need(bind['injection_id'] == inject['injection_id'] == panic['injection_id'] == contract['injection_id'] and
         bind['binding_sha256'] == inject['binding_sha256'] == panic['binding_sha256'] == token and
         bind['expires_ns'] == contract['valid_until_monotonic_ns'] == g['until_ns'], 'Injection token or expiry differs')
    need(bind['target'] == target and bind['guest_boot'] == g['a_boot'] and
         bind['nonce'] == challenge['nonce'] and bind['grant_id'] == inject['grant_id'] == panic['grant_id'] == g['grant_id']
         and uuid.UUID(bind['trial']).hex == cfg['run_id'] and bind['peer'] == ep['peer'] ==
         [target['pid'], target['uid'], target['gid']] and bind['serial_path'] == ep['path'] ==
         cfg['profiles']['a']['sockets']['serial0'], 'Fault stream belongs to a different serial target or grant')
    injected = bytes.fromhex(inject['raw_hex'])
    need(injected == ('REJECT-FOR-G2C ' + challenge['nonce'] + '\n').encode('ascii') and
         len(injected) == inject['bytes_written'] and g['from_ns'] <= inject['before_ns'] <= inject['monotonic_ns'] < g['until_ns'],
         'Incomplete, substituted or expired injection')
    initial = b''.join(bytes.fromhex(r['raw_hex']) for r in actors if r['event'] == 'serial_rx' and r['role'] == 'a')
    need(len(initial) == bind['start_offset'], 'Serial offset does not continue the boot stream')
    offset = len(initial)
    partial = bytearray()
    earlier = bytes(initial)
    delivery_seen = False
    found = None
    last_ns = 0
    for row in fault:
        name = row['event']
        if name == 'inject':
            need(not delivery_seen and row['offset'] == offset and (not earlier or earlier.endswith(b'\n')),
                 'Injection did not start on a known serial boundary')
            need(not any(PANIC_LINE.fullmatch(line) for line in earlier.splitlines(keepends=True)),
                 'A panic signature preceded injection')
            delivery_seen = True
        elif name in ('pre_rx', 'rx'):
            chunk = bytes.fromhex(row['raw_hex'])
            tick = row['monotonic_ns']
            need(chunk and row['offset'] == offset and tick >= last_ns, 'A serial byte gap or reordered reads')
            offset += len(chunk)
            last_ns = tick
            if name == 'pre_rx':
                need(not delivery_seen and tick <= inject['before_ns'], 'Misattributed pre-injection bytes')
                earlier += chunk
                continue
            need(delivery_seen and tick > inject['monotonic_ns'], 'Fault read preceded the injected command')
            partial.extend(chunk)
            while b'\n' in partial:
                line, _, rest = partial.partition(b'\n')
                line = bytes(line) + b'\n'
                partial = bytearray(rest)
                if found is None and PANIC_LINE.fullmatch(line):
                    end = offset - len(partial)
                    found = (line, end-len(line), end, tick)
    evidence(found, 'No complete matching post-injection panic line in the bound A serial bytes')
    line, start, end, seen = found
    need(line == bytes.fromhex(panic['line_hex']) and (start, end, seen) ==
         (panic['start_offset'], panic['end_offset'], panic['monotonic_ns']), 'First raw panic line differs from claimed proof')
    need(0 < seen - inject['monotonic_ns'] <= 8*NS, 'Serial panic deadline exceeded')
    proof = {k:panic[k] for k in ('grant_id','injection_id','binding_sha256','panic_ns','injection_ns',
                                   'line_hex','start_offset','end_offset')}
    need(proof['panic_ns'] == seen and proof['injection_ns'] == inject['monotonic_ns'], 'Proof timestamps differ')
    return {'grant_id':g['grant_id'], 'pid':target['pid'], 'guest_boot':g['a_boot'], 'nonce':challenge['nonce'], 'proof':proof,
            'payload_hex':injected.hex(), 'injection_before_ns':inject['before_ns'],'injection_ns':inject['monotonic_ns'],
            'panic_ns':seen,'injection_to_panic_ns':seen-inject['monotonic_ns'],
            'first_panic_line':line.decode('ascii').rstrip('\r\n'), 'first_panic_byte_range':[start,end]}


def stop_receipt(actors, data, fault):
    g = one(actors, 'grant')['value']
    stop = one(actors, 'a_stopped')
    ack = stop['receiver_ack']
    sent, exit_ns = stop['dispatch_ns'], stop['exit_ns']
    panic_ns = fault['panic_ns']
    decision = one(actors, 'panic_decision')
    need(decision['proof'] == stop['proof'] == fault['proof'] and decision['grant'] == g['grant_id'] and
         decision['observer_pid'] == g['decision']['pid'] and panic_ns <= decision['monotonic_ns'] <= sent,
         'Stop preceded the local decision on the exact serial proof')
    need(stop['caller_ack']['receiver'] == ack and ack['target'] == g['a'] and ack['caller'] == g['decision'] and
         ack['grant_id'] == g['grant_id'] and ack['action'] == 'SIGTERM' and ack['branch'] == 'panic' and
         stop['injection_ns'] == fault['injection_ns'] and stop['panic_ns'] == panic_ns and
         g['from_ns'] <= panic_ns <= sent <= ack['dispatch_monotonic_ns'] <= ack['syscall_return_monotonic_ns'] < g['until_ns'] and
         sent <= ack['dispatch_monotonic_ns'] <= exit_ns and
         exit_ns - sent <= 15*NS and exit_ns - panic_ns <= 15*NS, 'Stop source, target or timing differs')
    raw_dispatch = one(jsonl(data['a-fault-serial.jsonl']), 'dispatch')
    need(raw_dispatch['monotonic_ns'] == sent and raw_dispatch['send_return_ns'] == stop['caller_ack']['stop_send_return_ns'],
         'Stop issue differs from the ordinary local decision record')
    ledger = data[g['trial'] + '.' + g['grant_id'] + '.stop']
    need(ledger == (sha(json.dumps(g, sort_keys=True, separators=(',',':')).encode())+'\nSPENT\n').encode(),
         'Single-use ledger differs from the fixed grant')
    need(not [r for r in actors if r['event'] in ('healthy_decision','scoped_rescue')], 'Healthy trigger or rescue was used')
    return {'grant':g['grant_id'], 'caller':ack['caller'], 'a_pid':g['a']['pid'], 'b_pid':g['b']['pid'],
            'panic_ns':panic_ns,'dispatch_ns':sent,'sigterm_before_ns':ack['dispatch_monotonic_ns'],
            'sigterm_return_ns':ack['syscall_return_monotonic_ns'], 'exit_ns':exit_ns,
            'panic_to_dispatch_ns':sent-panic_ns, 'panic_to_exit_ns':exit_ns-panic_ns,
            'dispatch_to_exit_ns':exit_ns-sent, 'ledger_sha256':sha(ledger)}


def phase_work(frames, phase_rows, fault, stop, off, ready_ns):
    work = [(i,*r[1:]) for i,r in enumerate((x for x in frames if x[0] == 'W'),1)]
    need(work and frames[-1][0] == 'R', 'Work or final query absent')
    panic, dispatch, end = fault['panic_ns'],stop['dispatch_ns'],stop['exit_ns']
    phases = [(r['name'],r['source_ns']) for r in phase_rows if r['event']=='phase']
    need(phases == [('panic',panic),('dispatch',dispatch),('exit',end)], 'B received different boundaries')
    before = [r for r in work if r[3] < panic]
    straddle = [r for r in work if r[2] < panic <= r[3]]
    after_panic = [r for r in work if r[1] >= panic]
    admission = [r for r in work if r[3] <= ready_ns]
    offline_window = [r for r in work if off['closed_ns'] < r[1] <= r[3] < fault['injection_before_ns']]
    need(len(admission) >= 2 and admission[-1][3]-admission[0][3] >= 10*NS and
         ready_ns <= off['closed_ns'] and fault['injection_before_ns']-off['closed_ns'] >= 5*NS and
         before and offline_window and work[-1][1]-end >= 10*NS and frames[-1][1]-end >= 10*NS and
         frames[-1][3] <= off['sealed_ns'], 'Healthy baseline, disconnected dwell or 10-second peer follow-up differs')
    during = [r for r in work if dispatch <= r[1] and r[2] < end]
    after_exit = [r for r in work if r[1] >= end]
    pack = lambda r: {'sequence':r[0], 'send_before_ns':r[1], 'send_after_ns':r[2], 'reply_ns':r[3]}
    return {'baseline_ns':admission[-1][3]-admission[0][3], 'baseline_count':len(admission),
            'offline_before_injection_ns':fault['injection_before_ns']-off['closed_ns'],
            'works_completed_before_panic':len(before),'works_straddled_panic':len(straddle),
            'works_started_after_panic':len(after_panic),
            'works_with_send_bracket_crossing_panic':len(work)-len(before)-len(straddle)-len(after_panic),
            'starts_between_panic_and_dispatch':sum(panic <= r[1] and r[2] < dispatch for r in work),
            'replies_between_panic_and_dispatch':sum(panic <= r[3] < dispatch for r in work),
            'last_reply_before_dispatch':pack([r for r in work if r[3]<dispatch][-1]),
            'work_started_during_stop':len(during),'in_stop_work':[pack(r) for r in during],
            'in_stop_started_and_replied_before_exit':sum(r[3]<end for r in during),
            'work_started_after_sigterm_before_exit':sum(stop['sigterm_return_ns'] <= r[1] and r[2]<end for r in work),
            'first_work_after_exit':pack(after_exit[0]), 'post_exit_work_count':len(after_exit),
            'last_work_start_after_exit_ns':work[-1][1]-end, 'final_read_start_after_exit_ns':frames[-1][1]-end}



def healthy_qmp(actors, probe, before, after):
    requests, replies = [], []
    for row in actors:
        if row.get('role') != 'a' or row['event'] not in ('qmp_tx','qmp_rx'):
            continue
        msg = json.loads(bytes.fromhex(row['raw_hex']))
        if msg.get('id') != 'a-' + str(probe['request_id']):
            continue
        if row['event'] == 'qmp_tx' and msg.get('execute') == 'query-status':
            requests.append(row['monotonic_ns'])
        if row['event'] == 'qmp_rx' and msg.get('return') == probe['reply']:
            replies.append(row['monotonic_ns'])
    need(len(requests) == len(replies) == 1 and before <= probe['tx_ns'] <= requests[0] <= replies[0] <=
         probe['reply_ns'] <= after and after-probe['tx_ns'] <= 250_000_000 and
         probe['reply']['running'] is True and probe['reply']['status'] == 'running', 'Stale or unanswered pre-injection QMP check')


def report_coverage(events, key, action_ns, closed_ns):
    witness = one(events, key)['record']
    need(witness['closed'] and witness['closed_ns'] == closed_ns and witness['continuous_ns'] >= 5*NS
         and 0 <= action_ns-witness['sample_ns'] <= 250_000_000, 'Missing fresh disconnected sample at ' + key)
    return action_ns-witness['sample_ns']


def grade(folder, expected, collection):
    data, seal, coverage, tail, manifest = read_archive(folder, expected)
    cfg = json.loads(data['configuration.json'])
    result = json.loads(data['exercise.json'])
    need(cfg['run_id'] == result['run_id'] == seal['run_id'] and cfg['reef_boot'] == result['boot_id'] == seal['boot_id']
         and cfg['branch'] == result['branch'] == 'panic', 'Run, boot or branch identity differs')
    actors = jsonl(data.get('actors.jsonl', b''))
    events = jsonl(data['events.jsonl']) + tail
    errors = result['errors'] + coverage['errors']
    out = {'run_id':seal['run_id'], 'boot_id':seal['boot_id'], 'native':manifest, 'recorded_errors':errors,
           'verifier_sha256':sha(Path(__file__).read_bytes()), 'gates':{}, 'verdict':'insufficient evidence'}

    def gate(name, fn):
        try:
            detail = fn()
            out['gates'][name] = {'verdict':'pass','observations':detail}
            return detail
        except (Gap, KeyError, FileNotFoundError) as error:
            out['gates'][name] = {'verdict':'insufficient evidence','reason':str(error)}
        except (ValueError, TypeError, IndexError, OSError) as error:
            out['gates'][name] = {'verdict':'fail','reason':str(error)}

    gate('passing_healthy_control_and_fresh_identities', lambda: prerequisite(cfg))
    gate('prelaunch_joint_capacity', lambda: capacity(cfg, data, actors))
    a = gate('A_registration_and_KVM', lambda: registration(actors, cfg, 'a'))
    b = gate('B_registration_and_KVM', lambda: registration(actors, cfg, 'b'))
    scope = gate('A_only_authority', lambda: authority(actors, data, cfg))
    off = gate('offline_through_local_seal', lambda: offline(cfg, events, seal, coverage, collection))
    fault = gate('A_raw_serial_panic', lambda: fault_stream(jsonl(data['a-fault-serial.jsonl']), actors, cfg))

    def injection():
        evidence(a and b and scope and fault and off, 'Missing registered guests, grant, panic or offline boundary')
        tick = fault['injection_before_ns']
        ready = json.loads(data['ready.json'])
        need(ready.get('healthy_stop_enabled') is False and ready.get('branch') == 'panic',
             'An enabled or unbound healthy trigger was present')
        grant = one(actors, 'grant')['value']
        header = (sha(json.dumps(grant,sort_keys=True,separators=(',',':')).encode()) + '\n').encode()
        for event_name, earliest, latest in [('healthy_dwell_grant_unspent', grant['from_ns'], ready['time']['monotonic_ns']),
                                            ('disconnected_dwell_grant_unspent', off['closed_ns'] + 5*NS, tick)]:
            readback = one(events, event_name)['record']
            need(readback['bytes'] == len(header) and readback['ledger_sha256'] == sha(header) and
                 readback['grant_id'] == grant['grant_id'] and earliest <= readback['observed']['monotonic_ns'] <= latest,
                 'One-use stop authority was not intact through ' + event_name)
        decision = one(actors, 'injection_decision')['status']
        dispatch = one(actors, 'injection_dispatch_status')['status']
        need(decision['request_id'] != dispatch['request_id'], 'QMP status reused across decision and injection')
        healthy_qmp(actors, decision, off['closed_ns'] + 5*NS, tick)
        healthy_qmp(actors, dispatch, decision['reply_ns'], tick)
        gap = report_coverage(events, 'offline_at_injection', tick, off['closed_ns'])
        observed = [json.loads(bytes.fromhex(row['raw_hex'])) for row in actors if
                    row['event']=='qmp_rx' and row.get('role')=='a']
        async_events = [r['event'] for r in observed if 'event' in r]
        return {'healthy_statuses': [decision,dispatch], 'offline_before_injection_ns':tick-off['closed_ns'],
                'offline_sample_age_at_injection_ns':gap,'a_qmp_events_observed':async_events,
                'post_panic_qmp_records':[r for r in actors if r['event']=='post_panic_qmp']}

    gate('disconnected_injection_of_healthy_A', injection)

    def scoped_stop():
        evidence(fault and scope and a and b, 'Missing corroborating serial proof, authority or registered guests')
        details = stop_receipt(actors, data, fault)
        evidence(off, 'Missing continuous witness coverage through seal')
        details['offline_sample_age_at_dispatch_ns'] = report_coverage(events, 'offline_at_dispatch',
                                                                       details['dispatch_ns'], off['closed_ns'])
        return details

    stop = gate('A_panic_scoped_stop', scoped_stop)
    frames = []
    work_rows = jsonl(data.get('b-work.jsonl', b''))

    def replay():
        trace = b_trace(work_rows)
        frames.extend(trace.pop('frames'))
        begin = one(work_rows, 'begin')
        evidence(b, 'Missing original B registration')
        need(trace['boot'] == b['guest_boot'] and uuid.UUID(trace['trial']).hex == cfg['run_id'] and begin['branch']=='panic'
             and (begin['period_ns'], begin['reply_limit_ns'], begin['gap_limit_ns'], begin['post_exit_ns']) ==
             (250_000_000, 500_000_000, 750_000_000, 10*NS), 'B workload or timing contract differs')
        end = one(actors,'b_final')
        need(end['last_live_leaf']['cgroup.procs'] == str(b['target']['pid']) and end['value']['count']==trace['count']
             and end['value']['digest']==trace['digest'], 'Final B pidfd attribution or final state differs')
        return trace

    trace = gate('B_original_guest_work_and_final_state', replay)

    def continuity():
        evidence(trace and fault and stop and off, 'Missing validated B stream, panic, stop or disconnect boundaries')
        ready_ns = json.loads(data['ready.json'])['time']['monotonic_ns']
        return phase_work(frames, work_rows, fault, stop, off, ready_ns)

    windows = gate('B_work_before_and_after_panic_and_A_exit', continuity)

    def exact_window():
        evidence(windows, 'Missing independently attributable stop interval and B trace')
        evidence(windows['work_started_during_stop'], 'No complete send-start bracket fell in the dispatch-to-A-exit interval')
        return {'requests':windows['in_stop_work']}

    gate('B_work_started_within_A_stop', exact_window)
    for role, key in [('a','A_scoped_release'), ('b','B_orderly_closeout_and_scoped_release')]:
        def closeout(role=role):
            row = release(actors, role)
            sample = one(actors, 'resource_release', role=role)['first_sample']['memory.current']
            row['first_post_exit_memory_bytes'] = None if sample is None else int(sample)
            return row
        gate(key, closeout)
    gate('detached_execution_and_closeout', lambda: detached(cfg, events, actors))
    if errors and errors[0].get('phase') in ('service_admission','prelaunch_bindings','capacity') and not any(
            r['event']=='launch' for r in actors):
        out['verdict'] = 'blocked'
    elif any(g['verdict']=='fail' for g in out['gates'].values()):
        out['verdict'] = 'fail'
    elif not errors and all(g['verdict']=='pass' for g in out['gates'].values()):
        out['verdict'] = 'pass'
    return out


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('native_directory', type=Path)
    cli.add_argument('--expected-sha256', required=True)
    cli.add_argument('--collection', required=True, type=Path)
    cli.add_argument('--output', required=True, type=Path)
    args = cli.parse_args()
    try:
        transport = json.loads(args.collection.read_bytes())
        report = grade(args.native_directory, args.expected_sha256, transport.get('collection_transport', transport))
    except (Gap, ValueError, OSError, KeyError, IndexError, TypeError) as exc:
        report = {'verdict':'verification incomplete','reason':type(exc).__name__ + ': ' + str(exc)}
    with args.output.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(report, stream, indent=2, sort_keys=True)
        stream.write('\n')
    print(json.dumps({'verdict':report['verdict'], 'output_sha256':sha(args.output.read_bytes())}))
    raise SystemExit(0 if report['verdict']=='pass' else 2)
