"""Read live resource admission on Reef while both restricted launch waiters are idle."""

from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import time
from zoneinfo import ZoneInfo


CG = Path('/sys/fs/cgroup')
SYSTEM = CG / 'system.slice'
MIB = 1024 ** 2
RAW = 32 * MIB
ARCHIVE = 33 * MIB
CLOSEOUT = 64 * MIB
METADATA = MIB
REEF_WORKING_MARGIN = 256 * MIB
NY = ZoneInfo('America/New_York')
FIELDS = ('cgroup.type', 'cgroup.controllers', 'cgroup.subtree_control', 'cgroup.events',
          'cpu.max', 'cpuset.cpus.effective', 'cpu.stat', 'memory.max', 'memory.high',
          'memory.current', 'memory.peak', 'memory.swap.max', 'memory.swap.current',
          'memory.events', 'pids.max', 'pids.current', 'pids.peak', 'io.max')


def stamp():
    return {'new_york': datetime.now(NY).isoformat(timespec='microseconds'),
            'monotonic_ns': time.monotonic_ns()}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def group_row(path):
    st = path.stat()
    row = {'path': str(path), 'device': st.st_dev, 'inode': st.st_ino, 'observed': stamp()}
    for name in FIELDS:
        try:
            row[name] = (path / name).read_text().strip()
        except FileNotFoundError:
            row[name] = None
    if path.parent == SYSTEM:
        row['members'] = [int(p) for p in (path / 'cgroup.procs').read_text().split()]
    return row


def group_path(pid):
    unified = [s[3:] for s in Path(f'/proc/{pid}/cgroup').read_text().splitlines()
               if s.startswith('0::/')]
    require(len(unified) == 1, 'Missing unified cgroup membership')
    return (CG / unified[0].lstrip('/')).resolve(strict=True)


def leaf_path(raw):
    path = Path(raw)
    if str(path).startswith('/system.slice/'):
        path = CG / str(path).lstrip('/')
    require(path.is_absolute() and path.resolve(strict=True) == path and path.parent == SYSTEM,
            'Unexpected cgroup location')
    return path


def views_for_role(role, trial, pid):
    work = Path('/run/reef-g2c') / trial / role
    row = Path(f'/proc/{pid}/status').read_text().splitlines()
    ids = {k: tuple(map(int, next(s for s in row if s.startswith(k + ':')).split()[1:]))
           for k in ('Uid', 'Gid', 'Groups')}
    uid, gid = (982, 982) if role == 'a' else (981, 981)
    require(set(ids['Uid']) == {uid} and set(ids['Gid']) == {gid} and
            992 in ids['Groups'] and set(ids['Groups']) <= {gid, 992},
            'Restricted waiter credentials differ from the installed role')
    code = ('import json,os,sys; p=sys.argv[1]; s=os.statvfs(p); t=os.stat(p); '
            'print(json.dumps(dict(uid=os.geteuid(),gid=os.getegid(),groups=os.getgroups(),'
            'path=p,device=t.st_dev,inode=t.st_ino,available=s.f_bavail*s.f_frsize,'
            'free_inodes=s.f_favail,write=os.access(p,os.W_OK|os.X_OK,effective_ids=True))))')
    run = subprocess.run(['/usr/bin/python3', '-I', '-B', '-c', code, str(work)],
                         user=uid, group=gid, extra_groups=ids['Groups'], timeout=5, check=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         cwd='/', env={'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'})
    result = json.loads(run.stdout)
    require(result['uid'] == uid and result['gid'] == gid and result['write'] and
            result['available'] >= METADATA and result['free_inodes'] >= 16,
            'Private work filesystem cannot admit socket and metadata growth')
    return result


def check_budget(row, limit, increment, proof):
    # An unlimited ancestor has no finite arithmetic constraint at this level.
    if row[limit] == 'max':
        return {'limit': 'max', 'additional': increment}
    capacity = int(row[limit])
    usage = int(row[{'memory.max': 'memory.current', 'memory.high': 'memory.current',
                     'pids.max': 'pids.current'}[limit]])
    require(usage + increment <= capacity, proof)
    return {'limit': capacity, 'current': usage, 'additional': increment,
            'remaining_after_peak': capacity - usage - increment}


def cpu_budget(row):
    quota, period = row['cpu.max'].split()
    return None if quota == 'max' else int(quota) / int(period)


def inspect(evidence_dir, leaves, host_capacity, result):
    require(host_capacity.get('admitted') is True, 'Windows backing-store/compute capacity did not pass')
    require(set(leaves) == {'a', 'b'}, 'Both restricted waiter identities are required')
    result['boot_id'] = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    result['ancestors'] = {str(p): group_row(p) for p in (CG, SYSTEM)}
    roles, views = result['leaves'], result['work_filesystem_by_role']
    trial_ids = set()
    for role in ('a', 'b'):
        path = leaf_path(leaves[role]['path'])
        match = re.fullmatch(r'reef-g2c-([0-9a-f]{32})-' + role + r'\.service', path.name)
        require(match is not None, 'Unexpected role unit')
        trial_ids.add(match[1])
        pid = leaves[role]['pid']
        row = roles[role] = group_row(path)
        require(type(pid) is int and pid > 1 and row['members'] == [pid] and group_path(pid) == path,
                'The restricted waiter is not the sole process in its leaf')
        require(row['cgroup.type'] == 'domain' and row['cpu.max'] == '100000 100000' and
                row['memory.max'] == str(512 * MIB) and row['memory.swap.max'] == '0' and
                row['pids.max'] == '32', 'Effective child cgroup ceilings differ from the profile')
        row['cpu_affinity'] = sorted(os.sched_getaffinity(pid))
        views[role] = views_for_role(role, match[1], pid)
    require(len(trial_ids) == 1 and roles['a']['inode'] != roles['b']['inode'],
            'The two distinct leaves must belong to the same trial')
    supervisor_path = group_path('self')
    require(supervisor_path.parent == SYSTEM and str(supervisor_path) not in
            {r['path'] for r in roles.values()}, 'Supervisor must have a separate system service leaf')
    supervisor = result['supervisor'] = group_row(supervisor_path)
    groups = [roles['a'], roles['b'], supervisor]
    required_cores = sum(cpu_budget(g) for g in groups)
    # These are peak *additional* charges above current occupancy. Already charged
    # waiter memory and supervisor memory must not be counted again at ancestors.
    ram = sum(max(0, int(g['memory.max']) - int(g['memory.current'])) for g in groups)
    tasks = sum(max(0, int(g['pids.max']) - int(g['pids.current'])) for g in groups)
    all_cpus = set(os.sched_getaffinity(0)).intersection(*(r['cpu_affinity'] for r in roles.values()))
    require(len(all_cpus) >= required_cores + 1, 'CPU envelope lacks room for workloads, supervisor and Reef')
    result['cpu'] = {'common_eligible': sorted(all_cpus), 'combined_quota_cores': required_cores,
                     'reef_headroom_cores': len(all_cpus) - required_cores,
                     'proc_stat_first': Path('/proc/stat').read_text().splitlines()[0],
                     'loadavg': Path('/proc/loadavg').read_text().strip()}
    mem = {k: int(v.split()[0]) * 1024 for k, v in (s.split(':', 1) for s in
           Path('/proc/meminfo').read_text().splitlines()) if k in
           ('MemAvailable', 'MemTotal', 'Committed_AS', 'CommitLimit', 'SwapFree', 'SwapTotal')}
    result['physical_memory'] = {'raw_bytes': mem, 'remaining_group_ceilings': ram,
                                 'reef_working_margin': REEF_WORKING_MARGIN,
                                 'physical_headroom_after_budget': mem['MemAvailable'] - ram - REEF_WORKING_MARGIN,
                                 'overcommit_mode': Path('/proc/sys/vm/overcommit_memory').read_text().strip()}
    require(result['physical_memory']['physical_headroom_after_budget'] >= 0,
            'Reef available physical memory cannot cover the combined additional peak')
    if result['physical_memory']['overcommit_mode'] == '2':
        require(mem['CommitLimit'] - mem['Committed_AS'] >= ram,
                'Strict virtual-memory commit limit cannot admit the additional peak')
    aggregate = result['ancestors'][str(SYSTEM)]
    ancestor_cpu = cpu_budget(aggregate)
    require(ancestor_cpu is None or ancestor_cpu >= required_cores, 'System slice CPU quota too small')
    result['system_slice_budget'] = {
        'memory_max': check_budget(aggregate, 'memory.max', ram, 'Ancestor hard memory cap too small'),
        'memory_high': check_budget(aggregate, 'memory.high', ram, 'Ancestor memory high too small'),
        'tasks': check_budget(aggregate, 'pids.max', tasks, 'Ancestor task slots too few'),
        'cpu_quota_cores': ancestor_cpu}
    threads_max = int(Path('/proc/sys/kernel/threads-max').read_text())
    pid_max = int(Path('/proc/sys/kernel/pid_max').read_text())
    threads = int(Path('/proc/loadavg').read_text().split()[3].split('/')[1])
    result['global_tasks'] = {'threads_max': threads_max, 'pid_max': pid_max, 'active_tasks': threads,
                              'increment_to_group_ceilings': tasks}
    require(min(threads_max, pid_max) - threads >= tasks, 'Reef global task capacity is insufficient')
    fs = os.statvfs(evidence_dir)
    usable = fs.f_bavail * fs.f_frsize
    mount = subprocess.check_output(['/usr/bin/findmnt', '-n', '-T', str(evidence_dir),
                                     '-o', 'TARGET,SOURCE,FSTYPE,MAJ:MIN,OPTIONS'],
                                    text=True, timeout=5).strip()
    result['evidence_storage'] = {'mount': mount, 'device': evidence_dir.stat().st_dev,
        'raw_budget': RAW, 'overlapping_archive_budget': ARCHIVE, 'shared_closeout_floor': CLOSEOUT,
        'extra_metadata_allowance': METADATA, 'available_bytes': usable,
        'available_inodes': fs.f_favail, 'additional_bytes': RAW + ARCHIVE + CLOSEOUT + METADATA,
        'free_after_peak_and_floor': usable - RAW - ARCHIVE - CLOSEOUT - METADATA,
        'other_arbitrary_writers_future_growth': 'unknown; mount is shared',
        'branch_growth_scope': 'RAM-only guests; AF_UNIX work on /run; installed images and existing evidence occupy existing blocks.'}
    require(usable >= RAW + ARCHIVE + CLOSEOUT + METADATA and fs.f_favail >= 256,
            'Evidence filesystem cannot cover recording, overlapping seal and shared closeout reserve')
    result['work_filesystem_shared_budget'] = 2 * METADATA
    if views['a']['device'] == views['b']['device']:
        require(min(v['available'] for v in views.values()) >= 2 * METADATA,
                'Shared work filesystem cannot cover both sets of runtime metadata')
    if evidence_dir.stat().st_dev in {v['device'] for v in views.values()}:
        require(usable >= RAW + ARCHIVE + CLOSEOUT + 3 * METADATA,
                'Combined evidence and work filesystem cannot cover the full simultaneous peak')
    result['qualified_scope'] = ('Admission snapshot for the branch and its bounded participants. CPU service is shared; '
                                 'future unscheduled demand by unrelated users is not reserved. io.max, when absent, '
                                 'does not furnish an I/O throughput guarantee.')


def admission(evidence_dir, leaves, host_capacity):
    """Persist the original readings even on refusal; a refused admission raises."""
    evidence_dir = Path(evidence_dir)
    result = {'schema': 'reef-g2c-healthy-capacity-v1', 'began': stamp(), 'admitted': False,
              'host_capacity': host_capacity, 'leaves': {}, 'work_filesystem_by_role': {}}
    try:
        inspect(evidence_dir, leaves, host_capacity, result)
        result['admitted'] = True
    except Exception as exc:
        result['failure'] = {'type': type(exc).__name__, 'message': str(exc)[:1000]}
        raise
    finally:
        result['ended'] = stamp()
        with (evidence_dir / 'capacity.json').open('x', encoding='utf-8') as handle:
            json.dump(result, handle, indent=2, sort_keys=True)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
    return result
