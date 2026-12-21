"""Validate one Bitbucket step from the expected pipeline. Never trust a client-supplied policy."""
import re


def upload_commands(step):
    rows = step.get('script_commands')
    if not isinstance(rows, list) or not rows:
        raise ValueError('missing script_commands')
    commands = []
    for row in rows:
        cmd = row.get('command') if isinstance(row, dict) else None
        if not isinstance(cmd, str) or not cmd.strip():
            raise ValueError('invalid script_commands')
        commands.append(cmd)
    return commands


def check_step(step, run_uuid, step_uuid):
    pattern = r'\{[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\}'
    if not all(isinstance(v, str) and re.fullmatch(pattern, v) for v in (run_uuid, step_uuid)):
        raise ValueError('invalid UUID format')
    if step.get('uuid') != step_uuid or (step.get('pipeline') or {}).get('uuid') != run_uuid:
        raise ValueError('wrong pipeline or step UUID')
    state = step.get('state') or {}
    if state.get('name') != 'COMPLETED' or (state.get('result') or {}).get('name') != 'SUCCESSFUL':
        raise ValueError('upload step did not succeed')
    return upload_commands(step)


def upload_digest(log, environment, build, commit):
    if not re.fullmatch(r'[a-z][a-z0-9_-]{0,47}', environment):
        raise ValueError('invalid environment ID')
    if not re.fullmatch(r'[1-9][0-9]*', str(build)) or not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('invalid build or commit')
    lines = [s for s in log.splitlines() if s.startswith(b'ARTIFACT_UPLOAD_')]
    prefix = ('ARTIFACT_UPLOAD_V1 %s %s %s ' % (environment, build, commit)).encode('ascii')
    if len(lines) != 1 or not re.fullmatch(re.escape(prefix) + rb'[0-9a-f]{64}', lines[0]):
        raise ValueError('missing, ambiguous or mismatched upload record')
    return lines[0][len(prefix):].decode('ascii')


def verify_upload(step, log, policy, run_uuid, step_uuid, build, commit):
    """After checking the source run, compare this digest with the isolated archive before deployment."""
    commands = check_step(step, run_uuid, step_uuid)
    if commands != policy['commands']:
        raise ValueError('unexpected upload command sequence')
    return upload_digest(log, policy['environment'], build, commit)
