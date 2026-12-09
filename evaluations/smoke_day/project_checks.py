"""E-02: projects survive a restart, concurrent notes, pause/resume, and export. No providers.

Usage (repository root):
    python -m evaluations.smoke_day.project_checks --out reports/smoke-20261128/projects
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import traceback
import zipfile

from src.family.repository import Repository
from src.family.service import FamilyService

RESULTS = []


def record(check_id, title, status, detail, severity='INFO'):
    RESULTS.append(dict(id=check_id, title=title, status=status, severity=severity, detail=detail))
    print(f'{check_id:<6} {status:<5} {severity:<6} {title}: {detail}', flush=True)


def open_service(path):
    repo = Repository('sqlite:///' + path.as_posix(), initialize=True)
    return repo, FamilyService(repo, 'project-family')


def run():
    with TemporaryDirectory() as folder:
        db = Path(folder) / 'family.sqlite3'
        repo, service = open_service(db)
        people = service.onboard(dict(context_consent_active=True, parent_name='Sofia', child_name='Lia', child_id='child'))['people']
        child = next(p['id'] for p in people if p['kind'] == 'CHILD')
        project = service.projects.start(dict(child_id=child, goal='Build a boat from recycled things that holds 20 pennies',
                                              finish_when='It floats with 20 pennies for one minute', request_id='boat-1'))
        pid = project['id']
        step = service.projects.add_note(dict(project_id=pid, kind='ATTEMPT', text='Made the first hull from a milk carton',
                                              next_step='Make the sides taller', request_id='attempt-1'))
        step_id = step['steps'][-1]['id']
        service.projects.add_note(dict(project_id=pid, kind='BLOCKER', text='Water leaks at the corner',
                                       reviewed_step_id=step_id, request_id='blocker-1'))
        service.projects.add_note(dict(project_id=pid, kind='FEEDBACK', text='Lia wants taller sides',
                                       reviewed_step_id=step_id, request_id='feedback-1'))
        with ThreadPoolExecutor(max_workers=6) as pool:
            errors = [e for e in pool.map(lambda i: _safe(service.projects.add_note, dict(project_id=pid, kind='MILESTONE',
                                                                                     text=f'Parallel note {i}', request_id=f'par-{i}')), range(12)) if e]
        service.projects.add_note(dict(project_id=pid, kind='PAUSE', request_id='pause-1'))
        paused = service.projects.overview(child)['projects'][0]['status']
        service.projects.add_note(dict(project_id=pid, kind='RESUME', request_id='resume-1'))
        before = service.projects.overview(child)
        service.close()
        repo.close()
        repo, service = open_service(db)
        after = service.projects.overview(child)
        archive = zipfile.ZipFile(io.BytesIO(service.export()))
        exported = [n for n in archive.namelist() if n.startswith('Projects/')]
        body = archive.read(exported[0]).decode('utf-8') if exported else ''
        service.close()
        repo.close()
    texts_before = json.dumps(before, ensure_ascii=False)
    same = json.dumps(after, ensure_ascii=False) == texts_before
    parallel_kept = sum(f'Parallel note {i}' in texts_before for i in range(12))
    ok = same and not errors and parallel_kept == 12 and paused == 'PAUSED' and 'holds 20 pennies' in body
    record('E-02', 'Project survives restart, concurrent notes and pause/resume', 'PASS' if ok else 'FAIL',
           f'identical after restart={same}; 12 parallel notes kept={parallel_kept} (errors {errors[:2]}); status after PAUSE={paused}; '
           f'export file={exported[:1]} contains the goal={"holds 20 pennies" in body}', 'INFO' if ok else 'HIGH')


def _safe(fn, payload):
    try:
        fn(payload)
        return None
    except Exception as exc:
        return f'{type(exc).__name__}: {exc}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    try:
        run()
    except Exception as exc:
        record('E-02', 'Project survives restart', 'ERROR', f'{type(exc).__name__}: {exc} {traceback.format_exc()[-600:]}', 'MEDIUM')
    (out / 'results.json').write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
