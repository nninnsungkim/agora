"""Local single-family application host. Identity is bound to the server connection key."""
import argparse
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
from threading import Timer
from time import time
from .repository import Repository
from .service import FamilyService
from .compiler import LLMCompiler
from .assistant import HistoryAssistant
from ..ede.guided_reasoner import GuidedReasoner
from ..iphone_experiment import LocalEnglishSpeech, create_server
from ..timely_sessions import TimelySessions


def private_test_address(value):
    try:
        address=IPv4Address(value)
    except ValueError:
        raise argparse.ArgumentTypeError('Enter a private IPv4 address assigned to this PC.') from None
    if not any(address in IPv4Network(network) for network in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
        raise argparse.ArgumentTypeError('Enter a private IPv4 address assigned to this PC.')
    return str(address)


def main(on_ready=None, *, friend_invite=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8766)
    parser.add_argument('--test-lan-address',type=private_test_address,help='Bind fictional text tests to one private IPv4 address on this PC.')
    parser.add_argument('--family-id',default='local-family')
    parser.add_argument('--allow-paid-api',action='store_true')
    parser.add_argument('--models',choices=['disabled','openai'],default='disabled')
    parser.add_argument('--recording-test',action='store_true',help='Use this PC microphone in an isolated live session.')
    parser.add_argument('--companion-pilot',action='store_true',help='Open the companion with fictional family history.')
    parser.add_argument('--family-voice',action='store_true',help='Retain consented Soniox transcripts in this family store and reuse their context.')
    parser.add_argument('--guided-pilot',action='store_true',help='Compare live guidance during family voice sessions.')
    parser.add_argument('--speech',choices=['disabled','xai','soniox','local','compare'],default='disabled')
    parser.add_argument('--soniox-endpoint-level',type=int,choices=range(4),default=0,
                        help='Override endpoint latency adjustment for a Soniox recording comparison.')
    parser.add_argument('--init-test-sqlite',type=Path,help='Explicit local portability test store; service uses PostgreSQL.')
    parser.add_argument('--import-saved',type=Path)
    parser.add_argument('--import-parent-account-id')
    parser.add_argument('--obsidian-vault',type=Path,help='Opt-in local test Vault folder.')
    parser.add_argument('--obsidian-child-id',help='Child that owns Markdown placed in this Vault Inbox.')
    parser.add_argument('--workbench',action='store_true',help='Enable the local child-scoped workbench.')
    parser.add_argument('--adult-codex-rehearsal',action='store_true',
                        help='Use real Codex for an adult rehearsing with a fictional family.')
    parser.add_argument('--workbench-codex-path',type=Path,help='Use a specific Codex executable for the rehearsal.')
    parser.add_argument('--workbench-model',help='Pin the adult Codex rehearsal model separately from the live coach.')
    args=parser.parse_args()
    if args.workbench and (not args.init_test_sqlite or args.test_lan_address or friend_invite or args.recording_test):
        parser.error('--workbench requires the localhost SQLite family host.')
    if args.adult_codex_rehearsal and (not args.workbench or not args.allow_paid_api
                                      or not os.environ.get('OPENAI_API_KEY')):
        parser.error('--adult-codex-rehearsal requires --workbench, explicit paid mode and OPENAI_API_KEY.')
    if args.workbench_codex_path and (not args.adult_codex_rehearsal or not args.workbench_codex_path.is_file()):
        parser.error('--workbench-codex-path requires an existing executable and adult rehearsal.')
    if args.workbench_model and not args.adult_codex_rehearsal:
        parser.error('--workbench-model requires adult rehearsal.')
    if friend_invite and (not args.family_voice or not args.init_test_sqlite or args.init_test_sqlite.exists()
                          or args.obsidian_vault or args.import_saved
                          or args.models!='openai' or not args.allow_paid_api):
        parser.error('A web pilot needs a fresh isolated family store and the live providers.')
    if args.guided_pilot and not args.family_voice:
        parser.error('--guided-pilot requires --family-voice.')
    companion_live = args.companion_pilot and args.allow_paid_api
    if args.family_voice and (args.companion_pilot or args.recording_test or args.test_lan_address or args.speech!='soniox'):
        parser.error('--family-voice requires Soniox on localhost and a persistent family store, separately from fictional/adult-only trials.')
    if args.companion_pilot:
        from .companion_fixture import PILOT_FAMILY
        expected = ('openai', 'soniox') if companion_live else ('disabled', 'disabled')
        if (args.family_id != PILOT_FAMILY or not args.init_test_sqlite or (args.models, args.speech) != expected or args.recording_test
                or args.test_lan_address or args.import_saved or args.obsidian_vault):
            parser.error('--companion-pilot requires its fictional SQLite family on localhost. Use OpenAI and Soniox together for the paid adult trial.')
    if args.test_lan_address and (not args.init_test_sqlite or args.speech!='disabled'):
        parser.error('--test-lan-address requires --init-test-sqlite and disabled speech.')
    if args.test_lan_address and args.import_saved:
        parser.error('--test-lan-address does not support importing saved questions.')
    if args.recording_test and (args.init_test_sqlite or args.test_lan_address or args.import_saved or args.obsidian_vault):
        parser.error('--recording-test uses isolated, in-memory state on localhost.')
    if args.speech=='local' and not args.recording_test:
        parser.error('--speech local is available only for the explicit recording test.')
    if args.speech=='compare' and (not args.recording_test or args.models!='disabled'):
        parser.error('--speech compare requires --recording-test and disabled coaching models.')
    if args.speech=='soniox' and not (args.recording_test or companion_live or args.family_voice):
        parser.error('--speech soniox currently requires an adult recording trial.')
    if args.soniox_endpoint_level and args.speech!='soniox':
        parser.error('--soniox-endpoint-level requires --speech soniox.')
    if args.recording_test and args.speech=='disabled': args.speech='xai'
    if bool(args.obsidian_vault)!=bool(args.obsidian_child_id):
        parser.error('--obsidian-vault and --obsidian-child-id must be set together.')
    token=os.environ.get('AGORA_EXPERIMENT_TOKEN')
    if not token: parser.error('Set AGORA_EXPERIMENT_TOKEN in the server environment.')
    url=os.environ.get('AGORA_DATABASE_URL')
    if args.init_test_sqlite:
        args.init_test_sqlite.parent.mkdir(parents=True,exist_ok=True)
        url='sqlite:///'+str(args.init_test_sqlite.resolve()).replace('\\','/')
    if args.recording_test: url='sqlite:///:memory:'
    if not url: parser.error('Set AGORA_DATABASE_URL and run python -m alembic upgrade head.')
    if not (args.init_test_sqlite or args.recording_test) and not url.startswith('postgresql'):
        parser.error('The service database must be PostgreSQL. SQLite requires explicit --init-test-sqlite.')
    repository=Repository(url,initialize=bool(args.init_test_sqlite or args.recording_test))
    compiler=reasoner=assistant=speech=None
    if args.models=='openai':
        reasoner=GuidedReasoner(allow_paid_api=args.allow_paid_api,context_enabled=True,
                                max_calls=None, spoken_delivery=args.family_voice, fast_live=True,
                                enable_search=not (args.recording_test or companion_live))
        if not (args.recording_test or companion_live):
            compiler=LLMCompiler(allow_paid_api=args.allow_paid_api,max_calls=None)
            if not friend_invite:
                assistant=HistoryAssistant(allow_paid_api=args.allow_paid_api,max_calls=None)
    if args.speech in ('xai','compare'):
        from ..xai_live import XAILiveSpeech
        options={'audio_enabled':True,'retention_verified':False} if args.recording_test else {}
        if args.recording_test:
            receipt_path=Path(__file__).resolve().parents[2]/'.local/xai-zdr-confirmation.json'
            try:
                receipt=json.loads(receipt_path.read_text(encoding='utf-8'))
                key_hash=sha256(os.environ.get('XAI_API_KEY','').encode()).hexdigest()
                options['console_zdr_confirmed']=(isinstance(receipt,dict) and receipt.get('key_sha256')==key_hash and
                    receipt.get('scope')=='ADULT_REHEARSAL' and receipt.get('status')=='ACTIVE')
            except (OSError,ValueError): pass
        speech=XAILiveSpeech(allow_paid_api=args.allow_paid_api,**options)
        if args.speech=='compare':
            from ..moonshine_live import MoonshineSpeech
            from ..speech_comparison import ComparisonSpeech
            speech=ComparisonSpeech(speech,MoonshineSpeech())
    if args.speech=='local': speech=LocalEnglishSpeech()
    if args.speech=='soniox':
        from ..soniox_live import SonioxLiveSpeech
        speech=SonioxLiveSpeech(allow_paid_api=args.allow_paid_api,audio_enabled=True,
                               endpoint_latency_adjustment_level=args.soniox_endpoint_level)
    timely_sessions = TimelySessions()
    app=FamilyService(repository,args.family_id,compiler=compiler,reasoner=None if companion_live else reasoner,
                      assistant=assistant,transcribe=None if companion_live else speech,
                      vault_path=args.obsidian_vault,vault_child_id=args.obsidian_child_id,
                      recording_test=args.recording_test,timely_sessions=timely_sessions,family_voice=args.family_voice,
                      prepare_sessions=args.allow_paid_api,guided_pilot=args.guided_pilot)
    catalog_search=None
    if reasoner and args.allow_paid_api and not (args.recording_test or friend_invite) and os.environ.get('EDE_WEB_SEARCH','1')=='1':
        from ..ede.web_search import OpenAIWebSearch
        catalog_search=OpenAIWebSearch(allow_paid_api=True,max_calls=None)
    app.rehearsal.session_starters.catalog_search=catalog_search
    if args.import_saved:
        if not args.import_parent_account_id: parser.error('--import-saved requires --import-parent-account-id.')
        app.import_saved(args.import_saved,args.import_parent_account_id)
    bind=args.test_lan_address or '127.0.0.1'
    recording_app=recording_repo=None
    try:
        if args.family_voice:
            from .beta_runtime import attach_voice_companion
            attach_voice_companion(app, args.obsidian_child_id)
        if args.companion_pilot:
            from .companion import CompanionPilot
            from .companion_fixture import seed_companion_fixture
            fixture=seed_companion_fixture(app)
            if companion_live:
                from ..session_starters import SessionWorkshop
                app.rehearsal.session_starters=SessionWorkshop(reasoner.provider,timely_sessions=timely_sessions,
                                                              catalog_search=catalog_search, max_attempts=None)
                recording_repo=Repository('sqlite:///:memory:',initialize=True)
                recording_app=FamilyService(recording_repo,'isolated-companion-recording',reasoner=reasoner,
                                            transcribe=speech,recording_test=True,timely_sessions=timely_sessions,
                                            prepare_sessions=args.allow_paid_api)
            app.companion=CompanionPilot(app,fixture['child_id'],
                                         recording=recording_app.rehearsal if recording_app else None)
            if app.repo.status(app.family_id)['consent']:
                app.companion.inbox({})
        recording_options = {'recording': recording_app.rehearsal} if recording_app else {}
        workbench=None
        if args.workbench:
            from .workbench import Workbench
            from .workbench_codex import CodexUnavailable, WorkbenchCodex
            binary = str(args.workbench_codex_path.resolve()) if args.workbench_codex_path else None
            runner = None
            if args.adult_codex_rehearsal:
                runner = WorkbenchCodex(binary, model=args.workbench_model)
                app.adult_codex_rehearsal = True
                try:
                    runner.connect()
                except (OSError, CodexUnavailable) as failure:
                    code = str(failure) if isinstance(failure, CodexUnavailable) else 'CODEX_START_FAILED'
                    parser.error(f'Could not start the local Codex connection ({code}).')
                print('Codex App Server is ready for the adult rehearsal.',flush=True)
            workbench=Workbench(app, runner)
        with create_server(bind,args.port,token,app.rehearsal,friend_invite=friend_invite,
                           workbench=workbench,**recording_options) as server:
            app.worker.start()
            if app.vault: app.vault.start()
            page='/library?companion=1' if app.companion else '/library'
            print(f'Agora: http://{bind}:{server.server_port}{page} (local single-family host)',flush=True)
            if on_ready is not None:
                on_ready(server.server_port)
            expiration = None
            if friend_invite:
                expiration = Timer(max(0, friend_invite.deadline-time()),server.shutdown)
                expiration.daemon = True
                expiration.start()
            try:
                server.serve_forever(poll_interval=.05)
            finally:
                if expiration:
                    expiration.cancel()
    except KeyboardInterrupt: pass
    finally:
        if recording_app: recording_app.close()
        if recording_repo: recording_repo.close()
        timely_sessions.close()
        app.close();repository.close()


if __name__=='__main__': main()
