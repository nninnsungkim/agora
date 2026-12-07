"""Create an independent Guided family service for an authenticated beta browser."""
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import re
from shutil import which

from ..ede.guided_reasoner import GuidedReasoner
from ..soniox_live import SonioxLiveSpeech
from ..timely_sessions import TimelySessions
from .companion import CompanionPilot
from .compiler import LLMCompiler
from .repository import Repository, stable
from .service import FamilyService
from .workbench import Workbench
from .workbench_codex import WorkbenchCodex


def attach_voice_companion(service, default_child=None):
    """Resume this family's saved child when a service is reopened."""
    family = service.family_id
    people = service.repo.listing(family)['people'] if service.repo.status(family)['consent'] else ()
    child = next((p['id'] for p in people if p['kind'] == 'CHILD'), default_child or stable(family, 'child'))
    service.companion = CompanionPilot(service, child)


def account_codex_runner(*, live_providers):
    if not live_providers or not os.environ.get('OPENAI_API_KEY'):
        return None
    executable = which(os.environ.get('AGORA_WORKBENCH_CODEX') or 'codex')
    if executable:
        return WorkbenchCodex(executable, model=os.environ.get('AGORA_WORKBENCH_MODEL'))
    return None


@dataclass
class HouseholdRuntime(AbstractContextManager):
    service: FamilyService
    _resources: ExitStack
    workbench: Workbench | None = None

    def close(self):
        self._resources.close()

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()


def open_household(root: Path, family_id: str, *, live_providers: bool = True,
                   timely_sessions=None, account_workbench=False, hosted_limits=None) -> HouseholdRuntime:
    """Open an issued household ID in its own store; requests cannot select this ID."""
    if not isinstance(family_id, str) or not re.fullmatch(r'[0-9a-f]{32}', family_id):
        raise ValueError('Invalid beta household ID.')
    directory = Path(root).resolve() / family_id
    directory.mkdir(parents=True, exist_ok=True)
    with ExitStack() as resources:
        database = directory / 'family.sqlite3'
        repo = Repository('sqlite:///' + database.as_posix(), initialize=True)
        resources.callback(repo.close)
        reasoner = compiler = None
        text_enabled = live_providers and (not account_workbench or bool(os.environ.get('OPENAI_API_KEY')))
        speech_enabled = live_providers and (not account_workbench or bool(os.environ.get('SONIOX_API_KEY')))
        if text_enabled:
            reasoner = GuidedReasoner(allow_paid_api=True, context_enabled=True, max_calls=None,
                                      spoken_delivery=True, fast_live=True, enable_search=hosted_limits is None)
            compiler = LLMCompiler(allow_paid_api=True, max_calls=None)
            if timely_sessions is None:
                timely_sessions = TimelySessions()
                resources.callback(timely_sessions.close)
        speech = SonioxLiveSpeech(allow_paid_api=speech_enabled, audio_enabled=speech_enabled)
        service = FamilyService(repo, family_id, compiler=compiler, reasoner=reasoner,
                                transcribe=speech, timely_sessions=timely_sessions, family_voice=True,
                                prepare_sessions=text_enabled,
                                planning_budget_path=directory.parent / 'planning-usage.sqlite3')
        resources.callback(service.close)
        if hosted_limits:
            service.planning_budget.hosted_limits = hosted_limits
            ledger = (service.planning_budget, family_id)
            speech.hosted_budget = ledger
            if reasoner:
                reasoner.provider.hosted_budget = ledger
                compiler.provider.hosted_budget = ledger
        attach_voice_companion(service)
        workbench = None
        if account_workbench:
            # Each family's native threads and preview grants stay with its own service.
            # Process startup is lazy so login, history and other families do not wait for Codex.
            workbench = Workbench(service, account_codex_runner(live_providers=live_providers),
                                  account_budget=service.planning_budget)
            resources.callback(workbench.close)
        if text_enabled:
            service.worker.start()
        return HouseholdRuntime(service, resources.pop_all(), workbench)
