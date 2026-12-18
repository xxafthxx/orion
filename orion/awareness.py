"""Evidence-based runtime status. No model inference, restart or automatic remediation."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import httpx
from . import config


def files(root, verification=False):
    root=Path(root).resolve()
    selected=[]
    for folder in ('orion', 'ui') + (('scripts',) if verification else ()):
        base=root/folder
        if base.exists():
            selected += [p for p in base.rglob('*') if p.is_file() and p.suffix in ('.py','.js','.css','.html')
                         and '__pycache__' not in p.parts and 'vendor' not in p.parts and not p.is_symlink()]
    selected += [root/name for name in ('config.yaml','requirements.txt') if (root/name).is_file()]
    result={}
    for path in sorted(selected):
        if not path.resolve().is_relative_to(root):
            continue
        name=path.relative_to(root).as_posix()
        try:
            result[name]=hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            result[name]='unreadable'
    return result


def digest(manifest):
    return hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()


class Startup:
    def __init__(self, root):
        self.root=Path(root).resolve()
        self.captured_at=time.time()
        self.manifest=files(self.root)

    def changes(self):
        current=files(self.root)
        changed=sorted(name for name in self.manifest.keys()|current.keys() if self.manifest.get(name)!=current.get(name))
        backend=[name for name in changed if not name.startswith('ui/')]
        unreadable=[name for name,value in current.items() if value=='unreadable']
        return {'state':'inspection_incomplete' if unreadable else 'restart_required' if backend else 'matches_startup_snapshot',
                'unreadable_files':unreadable,
                'backend_changed':backend, 'hud_changed':[name for name in changed if name.startswith('ui/')],
                'captured_at':self.captured_at,
                'meaning':'Compares disk with startup source snapshot; not proof of arbitrary module hot-reloads.'}


STARTUP=Startup(config.ROOT)


def record_verification(root, before, results, live):
    root=Path(root)
    current=files(root,verification=True)
    report={'recorded_at':time.time(),'source_digest':digest(before), 'source_unchanged':before==current,
            'passed':sum(bool(r['ok']) for r in results), 'failed':sum(not r['ok'] for r in results),
            'live':bool(live), 'scope':'ORION self-test suite; not proof of all capabilities or generated-project quality.'}
    folder=root/'data';folder.mkdir(exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='verification-',suffix='.json',dir=folder)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as out: json.dump(report,out)
        os.replace(name,folder/'last-verification.json')
    finally:
        Path(name).unlink(missing_ok=True)


def verification(root):
    path=Path(root)/'data/last-verification.json'
    if not path.is_file(): return {'state':'not_recorded'}
    try:
        row=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(row,dict) or any(type(row.get(k)) is not int or row[k]<0 for k in ('passed','failed')):
            raise ValueError('Invalid verification counts')
        matching=row.get('source_unchanged') is True and row.get('source_digest')==digest(files(root,verification=True))
        return {**row,'matches_current_source':matching,
                'state':'passed_for_current_source' if matching and row.get('failed')==0 else
                        'failed_for_current_source' if matching else 'stale_or_changed_during_test'}
    except (OSError,ValueError,TypeError):
        return {'state':'unreadable_report'}


def probe():
    states={}
    urls={'ollama':str(config.get('llm.host','http://localhost:11434')).rstrip('/')+'/api/tags',
          'comfyui':'http://127.0.0.1:8188/system_stats'}
    with httpx.Client(timeout=2,trust_env=False) as api:
        for name,url in urls.items():
            try:
                response=api.get(url);response.raise_for_status();body=response.json()
                if not isinstance(body,dict): raise ValueError('Unexpected service response')
                if name=='ollama':
                    models={m.get('name') for m in body.get('models',[]) if isinstance(m,dict)}
                    states[name]={'reachable':True,'chat_model_installed':config.get('llm.model') in models,
                                  'coding_model_installed':config.get('engineers.local_model') in models}
                else:
                    states[name]={'reachable':isinstance(body.get('system'),dict),
                                  'generation_tested_now':False}
            except (httpx.HTTPError,ValueError,TypeError):
                states[name]={'reachable':False}
    return states


def status(check_services=True):
    from .tools import TOOLS, TASKS
    from . import jobstore
    available=set(TOOLS)
    groups={
        'image_analysis':['inspect_image'], 'image_editing':['edit_image'], 'local_image_generation':['generate_image','save_image'],
        'coding':['ask_claude_code','develop_orion'], 'coding_control':['control_coding_task','task_status'],
        'memory':['remember','recall','forget'], 'web_research':['web_search','read_page'],
        'computer_control':['click_on_screen','look_at_screen']}
    return {'pid':os.getpid(),'activation':STARTUP.changes(),
            'registered_tools':len(available),
            'capabilities':{name:{'available':all(t in available for t in names),
                                  'missing_tools':[t for t in names if t not in available]} for name,names in groups.items()},
            'models':{'chat':config.get('llm.model'),'local_coding':config.get('engineers.local_model'),
                      'local_backend':config.get('engineers.local_backend'),'flux':config.get('comfyui.model')},
            'services':probe() if check_services else {'state':'not_checked'},
            'verification':verification(config.ROOT),
            'coding':{'active':sum(t.finished is None and t.job is not None for t in TASKS.values()),
                      'interrupted_saved':len(jobstore.interrupted()),
                      'active_time_limit_minutes':config.get('engineers.job_timeout_minutes',45)},
            'limits':['A registered tool is not proof that a particular task will succeed.',
                      'Artifact/build checks do not certify all requirements or visual quality.',
                      'Self-development source isolation is not an OS security sandbox.',
                      'Coding time budgets do not meter provider tokens or spending.']}


def describe(report, focus="overview"):
    activation=report['activation']
    lines=[f"I have {report['registered_tools']} registered tools."]
    if activation.get('unreadable_files'):
        lines.append('Some source files could not be read; I cannot confirm whether all changes are loaded.')
    elif activation['backend_changed']:
        lines.append(f"Restart required: {len(activation['backend_changed'])} backend/configuration files differ from my startup snapshot. Saved changes are not confirmed loaded.")
    else:
        lines.append('My backend source and configuration match my startup snapshot.')
    if activation['hud_changed']: lines.append('HUD files changed; reload the HUD to pick them up.')
    activation_lines=lines[1:]
    enabled=[name.replace('_',' ') for name,value in report['capabilities'].items() if value['available']]
    lines.append('Available tool groups: '+', '.join(enabled)+'.')
    model_start=len(lines)
    lines.append(f"Configured chat model: {report['models']['chat']}; local coding model: {report['models']['local_coding']}.")
    for name,state in report['services'].items():
        if isinstance(state,dict): lines.append(f"{name}: {'reachable' if state.get('reachable') else 'not reachable'}.")
    model_lines=lines[model_start:]
    v=report['verification']
    if v['state']=='passed_for_current_source':
        lines.append(f"The recorded self-test passed {v['passed']} checks against the current disk source. That does not prove every task succeeds or that pending changes are loaded.")
    elif v['state']=='failed_for_current_source': lines.append(f"The recorded test has {v['failed']} failures against current disk source.")
    else: lines.append('There is no matching successful verification report for the current disk source; older results cannot certify it.')
    verification_line=lines[-1]
    if focus=="activation": return " ".join(activation_lines+[verification_line])
    if focus=="models": return " ".join(model_lines)
    if focus=="limits": return " ".join(report["limits"])
    lines.append(f"Coding: {report['coding']['active']} active jobs and {report['coding']['interrupted_saved']} interrupted saved jobs.")
    lines.append('My limits include model mistakes, incomplete visual/semantic verification, and time budgets rather than token/spend tracking.')
    return ' '.join(lines)
