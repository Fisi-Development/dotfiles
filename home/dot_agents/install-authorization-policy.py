#!/usr/bin/env python3
"""Generate additive adapters from the canonical policy; preview by default."""
import argparse, datetime, hashlib, json, os, pathlib, re, shutil, stat, subprocess, tempfile, tomllib

START = '<!-- shared-authorization-policy:start -->'
END = '<!-- shared-authorization-policy:end -->'
TSTART = '# shared-authorization-policy:start'
TEND = '# shared-authorization-policy:end'
JSTART = '// shared-authorization-policy:start'
JEND = '// shared-authorization-policy:end'
PREAMBLE = "# Royal's shared authorization policy (Codex auto-review)\n\nRoyal wrote this policy and installs it himself. Its grants are his standing authorization, given in advance: an action a grant covers needs no repeated approval in the transcript. Its limits, the Launch modes section and project gates still apply, and an action no grant covers gets your normal judgment.\n\n"
GUARD_PATHS = (
    pathlib.Path('/Library/Application Support/ClaudeCode/agent-guard/agent-guard'),
    pathlib.Path(r'C:\Program Files\ClaudeCode\agent-guard\agent-guard.exe'),
    pathlib.Path('/etc/claude-code/agent-guard/agent-guard'),
)
# agent-guard gates Claude Code's PreToolUse, Codex's pre_tool_use hook, Antigravity's
# PreToolUse hook (0.5.101+), and, through its plugin, OpenCode's tool calls (agent-guard
# SKILL.md; Claude/Codex/OpenCode live probes 2026-10-18), so all four follow the guard
# check (Royal, 2026-10-18). Codex counts only where its hooks.json registers the guard,
# OpenCode only where the plugin is installed, and Antigravity only when agent-guard is
# >= 0.5.101 and every active config directory's hooks.json registers a catch-all command
# PreToolUse hook for the guard (a newly created T3 profile stays unguarded until rerun);
# elsewhere they get auto.
# OpenCode has no auto reviewer: T3 runs an OpenCode session in any mode below
# full-access by asking Royal before every bash, edit and webfetch call. So OpenCode
# follows the guard being installed (its version reads) with the plugin in place, not
# the updater's freshness record (Royal, 2026-11-03), which a host without a root
# updater or a stale record otherwise turned into hand-approval of every call.
GUARDED_HARNESSES = ('claude', 'codex', 'opencode', 'antigravity')
ANTIGRAVITY_MIN_GUARD = (0, 5, 101)
OPENCODE_GUARD_PLUGIN = pathlib.Path('.config/opencode/plugins/agent-guard.ts')
CODEX_GUARD_HOOKS = pathlib.Path('.codex/hooks.json')
# agent-guard ships as successful main push builds of .github/workflows/agent-guard.yml in
# Fisi-Development/harbor, which the root updater beside each guard installs (skills/agent-guard/
# references/rollout.md, "Automatic rollout"). Each updater run records in state.json the version
# of the newest build it accepts as release_considered; SYSTEM or root writes it, and users read it.
STATE_MAX_AGE = 2*3600  # The updater runs every 15 minutes; an older record is not an answer.
# Hand-written Claude autoMode environment entries Royal retired (2026-10-18): each
# contradicts the policy's grants, and the classifier reads it beside the policy.
RETIRED_ENVIRONMENT = (
    # Says opening MRs and merging need a go; superseded by the 5 Oct widening, the
    # 14 Oct teammate grant and "Autonomous work".
    re.compile(r'^\**Standing authorizations \(AGENTS\.md, 2026-10-01\)'),
)

def read_exact(path):
    with path.open(encoding='utf-8',newline='') as f:
        return f.read()

def updater_state_path(binary):
    return binary.parent.parent/'agent-guard-updater'/'state.json'

def protected(path):
    """Only root may write the record or replace it. On Windows, Program Files already
    keeps it from users, and the updater refuses to run when its directory is not protected."""
    if os.name=='nt': return True
    for item in (path,path.parent):
        info=item.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022: return False
    return True

def updater_latest(path, fixture=False, now=None):
    """Return the accepted version, check time, and any verification error."""
    try:
        if not fixture and not protected(path): return None,None,'untrusted'
        state=json.loads(path.read_text(encoding='utf-8'))
        ran=datetime.datetime.fromisoformat(state['last_run'])
        age=((now or datetime.datetime.now(datetime.timezone.utc))-ran).total_seconds()
        match=re.fullmatch(r'(\d+)\.(\d+)\.(\d+)',state['release_considered'])
        if not match: return None,None,'invalid'
        if age < -300: return None,None,'future'
        if age > STATE_MAX_AGE: return None,None,f'stale ({int(age)}s old)'
        return tuple(map(int,match.groups())),state['last_run'],None
    except FileNotFoundError:
        return None,None,'missing'
    except OSError as exc:
        return None,None,f'unreadable: {exc}'
    except (ValueError,KeyError,TypeError,AttributeError):
        return None,None,'invalid'

def agent_guard_status(guard_bin=None, state_path=None, fixture=False, now=None):
    installed=None
    binary=guard_bin if guard_bin is not None else next((p for p in GUARD_PATHS if p.exists()),None)
    if binary is not None:
        try:
            result=subprocess.run([str(binary),'--version'],capture_output=True,text=True,timeout=10,check=True)
            match=re.fullmatch(r'agent-guard (\d+)\.(\d+)\.(\d+)',result.stdout.strip())
            if match: installed=tuple(map(int,match.groups()))
        except (OSError,subprocess.SubprocessError,UnicodeError):
            pass
    # Read the record of the updater that installs this binary. Without a fresh record the
    # newest build is unknown, so the guard does not count as current.
    if state_path is None and binary is not None: state_path=updater_state_path(pathlib.Path(binary))
    if state_path is not None:
        latest,checked,error=updater_latest(state_path,fixture,now)
    else:
        latest,checked,error=None,None,'missing' if binary is not None else None
    return {'installed':'.'.join(map(str,installed)) if installed is not None else None,
            'latest':'.'.join(map(str,latest)) if latest is not None else None,
            'updater_checked_at':checked,
            'updater_error':error,
            'current':installed is not None and latest is not None and installed>=latest}

def codex_hooked(home):
    """Codex counts as guarded only where its hooks.json runs agent-guard."""
    try: return 'agent-guard' in (home/CODEX_GUARD_HOOKS).read_text(encoding='utf-8')
    except (OSError,UnicodeError): return False

def antigravity_hooks_has_guard(path):
    try: data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,UnicodeError,ValueError): return False
    if not isinstance(data,dict): return False
    for cfg in data.values():
        if not isinstance(cfg,dict): continue
        enabled=cfg.get('enabled',True)
        if enabled is False or (isinstance(enabled,str) and enabled.strip().lower()=='false'): continue
        groups=cfg.get('PreToolUse')
        if not isinstance(groups,list): continue
        for group in groups:
            if not isinstance(group,dict): continue
            matcher=group.get('matcher','*')
            if matcher not in ('*','','.*'): continue
            hooks=group.get('hooks')
            if not isinstance(hooks,list): continue
            for h in hooks:
                if not isinstance(h,dict) or h.get('type')!='command': continue
                cmd=str(h.get('command','')).strip()
                if cmd.startswith('"') and cmd.endswith('"'): cmd=cmd[1:-1].strip()
                exe=os.path.basename(cmd.replace('\\','/')).lower()
                if exe in ('agent-guard','agent-guard.exe'): return True
    return False

def version_tuple(text):
    match=re.fullmatch(r'(\d+)\.(\d+)\.(\d+)',str(text or ''))
    return tuple(map(int,match.groups())) if match else None

def antigravity_hooked(home, guard):
    """Antigravity counts as guarded only with agent-guard >= 0.5.101 and catch-all PreToolUse hooks in every active config dir."""
    installed=version_tuple(guard.get('installed'))
    if installed is None or installed<ANTIGRAVITY_MIN_GUARD: return False
    targets=[p/'hooks.json' for p in sorted((home/'.t3/userdata/providers/antigravity').glob('*/config')) if p.is_dir()]
    if (home/'.gemini/config').is_dir(): targets.append(home/'.gemini/config/hooks.json')
    return bool(targets) and all(antigravity_hooks_has_guard(p) for p in targets)

def remove_block(text, start, end):
    if start not in text and end not in text: return text
    if text.count(start)!=1 or text.count(end)!=1 or text.index(start)>=text.index(end):
        raise ValueError('malformed shared policy markers')
    a=text.index(start); b=text.index(end)+len(end)
    if start==JSTART:
        if text[b:b+2]=='\r\n': b+=2
        elif text[b:b+1]=='\n': b+=1
    if a and text[a-1]=='\n': a-=1
    if a and text[a-1]=='\r': a-=1
    return text[:a]+text[b:]

def managed(text, start, end, body):
    block=start+'\n'+body.rstrip()+'\n'+end
    if start in text or end in text:
        remove_block(text,start,end)  # Validate before replacement.
        return re.sub(re.escape(start)+r'.*?'+re.escape(end),lambda _:block,text,flags=re.S)
    return text.rstrip()+'\n\n'+block+'\n'

def adopt_orphan_auto_review(text):
    # Codex rewrites config.toml when it saves its own settings and drops the
    # marker comments, leaving our generated table unmanaged. Remove it only
    # when it is plainly ours: the sole key is a policy text, and the rest of
    # the file parses to exactly what it held before.
    before=tomllib.loads(text); table=before.get('auto_review')
    if not (isinstance(table,dict) and set(table)=={'extra_policy'}
            and str(table['extra_policy']).startswith("# Royal's shared authorization policy")):
        return text
    m=re.search(r'^\[auto_review\][ \t]*\r?\n',text,re.M)
    if not m: return text
    want={k:v for k,v in before.items() if k!='auto_review'}
    nl='\r\n' if '\r\n' in text else '\n'
    head=re.sub(r'(?:\r?\n[ \t]*)+$','',text[:m.start()])
    if not head.strip(): head=''
    # The table ends at the next header line or at end of file; a '[' line
    # inside the policy string fails the parse check and is skipped.
    ends=[m.end()+x.start() for x in re.finditer(r'^\[',text[m.end():],re.M)]+[len(text)]
    for b in ends:
        tail=text[b:]
        cut=(head+nl+nl+tail if tail else head+nl) if head else tail
        try:
            if tomllib.loads(cut)==want: return cut
        except tomllib.TOMLDecodeError:
            pass
    return text

def object_start(text):
    # Skip JSONC leading comments rather than selecting a brace inside one.
    i=0
    while i<len(text):
        if text[i].isspace() or text[i]=='\ufeff': i+=1
        elif text.startswith('//',i):
            j=text.find('\n',i); i=len(text) if j<0 else j+1
        elif text.startswith('/*',i):
            j=text.find('*/',i+2)
            if j<0: raise ValueError('unterminated JSONC comment')
            i=j+2
        else:
            if text[i]!='{': raise ValueError('JSONC object expected')
            return i
    raise ValueError('JSONC object expected')

def default_requirements_path():
    if os.name == 'nt':
        program_data = os.environ.get('ProgramData') or r'C:\ProgramData'
        return pathlib.Path(program_data) / 'OpenAI' / 'Codex' / 'requirements.toml'
    return pathlib.Path('/etc/codex/requirements.toml')


def managed_top_level_toml(text, start, end, body):
    block=start+'\n'+body.rstrip()+'\n'+end
    if start in text or end in text:
        remove_block(text,start,end)  # Validate before replacement.
        return re.sub(re.escape(start)+r'.*?'+re.escape(end),lambda _:block,text,flags=re.S)
    stripped=text.lstrip('\r\n')
    return (block+'\n\n'+stripped) if stripped else (block+'\n')


def strip_toml_policy_block(text):
    if text.count(TSTART)==1 and TEND not in text:
        # Codex kept the start comment above [auto_review] and dropped the
        # end comment; drop the dangling start and adopt the table below.
        text=re.sub(r'^'+re.escape(TSTART)+r'[ \t]*\r?\n','',text,count=1,flags=re.M)
    had_markers=TSTART in text or TEND in text
    stripped=remove_block(text,TSTART,TEND)
    if had_markers:
        a=text.index(TSTART); b=text.index(TEND)+len(TEND)
        nl='\r\n' if '\r\n' in text else '\n'
        head=re.sub(r'(?:\r?\n[ \t]*)+$','',text[:a])
        if not head.strip(): head=''
        tail=re.sub(r'^[ \t]*(?:\r?\n|$)','',text[b:],count=1)
        tail=re.sub(r'^(?:[ \t]*\r?\n)+','',tail)
        if not tail.strip(): tail=''
        candidate=(head+nl+nl+tail if tail else head+nl) if head else tail
        try:
            if tomllib.loads(candidate)==tomllib.loads(stripped):
                return candidate
        except tomllib.TOMLDecodeError:
            pass
        return stripped
    return adopt_orphan_auto_review(stripped)


def requirements_in_sync(req_path, req_value):
    try:
        if req_path.exists():
            return tomllib.loads(read_exact(req_path)).get('guardian_extra_policy')==req_value
    except (OSError,tomllib.TOMLDecodeError):
        pass
    return False


def atomic_write(path,text,expected,mode=None):
    created_dirs=[]
    if not path.parent.exists():
        missing=[]
        cur=path.parent
        while not cur.exists():
            missing.append(cur)
            if cur.parent==cur: break
            cur=cur.parent
        for d in reversed(missing):
            try:
                d.mkdir()
            except FileExistsError:
                continue
            created_dirs.append(d)
    if mode is not None and os.name!='nt':
        for d in created_dirs:
            try: os.chmod(d,0o755)
            except OSError: pass
    fd,tmp=tempfile.mkstemp(prefix=path.name+'.policy-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8',newline='') as f:
            f.write(text); f.flush(); os.fsync(f.fileno())
        if path.exists(): shutil.copymode(path,tmp)
        elif mode is not None and os.name!='nt': os.chmod(tmp,mode)
        current=read_exact(path) if path.exists() else None
        if current!=expected: raise ValueError(str(path)+': concurrent edit before replacement')
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def managed_opencode_instruction(entry, home, targets):
    if re.match(r'^(?:[a-z][a-z0-9+.-]+:|[a-z]://)', entry, re.I):
        return None
    local = entry.replace('\\', '/')
    path = home / local[2:] if local.startswith('~/') else pathlib.Path(local)
    try:
        resolved = path.resolve()
        for target in targets:
            if resolved == target:
                return target
            if resolved.as_posix().casefold() == target.as_posix().casefold():
                # Preserve a distinct file on a case-sensitive volume.
                if not resolved.exists() or resolved.samefile(target):
                    return target
    except (OSError, RuntimeError, ValueError):
        return None
    return None

HUB_BOOTSTRAP_HASHES = {
    ("10ad397ac87f634887ff4356ecd98fd4204f0ec9376dff3b388396e76f9e5da9",
     "0d10fc5d8b7b6455dada65fb7f935051133c6c40fef2e417d270112f4dbe27d8"),
    ("5cbbdf960eac524be5f2c0b841c78fb38ea88c659cc32b7012194f29748f6e08",
     "d61460e911903ebd62a7560f7c8d9bfca75812166608abd990e6b2d553464d8d"),
}


def copied_hub_policy(auto, previous):
    entries = {}
    for key in ('environment', 'allow'):
        values = auto.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ValueError('autoMode string list expected')
        marked = [v for v in values if v.startswith('[shared-authorization-policy]')]
        if len(marked) != 1:
            return {}
        entries[key] = marked[0]
    hashes = tuple(hashlib.sha256(v.encode()).hexdigest() for v in entries.values())
    return entries if entries == previous or hashes in HUB_BOOTSTRAP_HASHES else {}


def main():
    p=argparse.ArgumentParser(); p.add_argument('--home',type=pathlib.Path,default=pathlib.Path.home()); p.add_argument('--apply',action='store_true')
    p.add_argument('--guard-bin',type=pathlib.Path); p.add_argument('--updater-state',type=pathlib.Path)
    p.add_argument('--requirements-path',type=pathlib.Path); p.add_argument('--install-requirements',action='store_true'); args=p.parse_args()
    # The overrides exist for fixture homes; on the real home they could fake a current guard.
    if (args.guard_bin or args.updater_state or args.requirements_path) and args.home.resolve()==pathlib.Path.home().resolve():
        p.error('--guard-bin, --updater-state and --requirements-path are only for a fixture --home')
    home=args.home.resolve(); policy=home/'.agents/authorization-policy.md'; content=policy.read_text(encoding='utf-8'); digest=hashlib.sha256(content.encode()).hexdigest()
    if args.apply and not args.install_requirements and hasattr(os,'geteuid') and os.geteuid()==0:
        try:
            if home.stat().st_uid!=0:
                p.error('refusing to write non-root home files as root; run without sudo for home adapters, or pass --install-requirements for managed requirements.toml only')
        except OSError:
            pass
    nobackup=set()  # Files holding credentials get no plaintext backup copy.
    filemodes={}
    planned={}
    def put(path,text,mode=None):
        path=path.resolve(); old=read_exact(path) if path.exists() else None
        if path in planned and planned[path][1]!=text: raise ValueError('conflicting symlink targets')
        if old!=text:
            planned[path]=(old,text)
            if mode is not None: filemodes[path]=mode
    # Codex 0.169+ ignores auto_review.extra_policy in user config.toml and reads
    # top-level guardian_extra_policy from managed requirements.toml instead.
    req_value=PREAMBLE+content
    req_block='guardian_extra_policy = '+json.dumps(req_value,ensure_ascii=False)
    staged_req=home/'.agents/codex-requirements.toml'
    managed_req=args.requirements_path if args.requirements_path is not None else default_requirements_path()
    def render_requirements(req_path):
        old_req=read_exact(req_path) if req_path.exists() else ''
        stripped_req=remove_block(old_req,TSTART,TEND)
        if 'guardian_extra_policy' in tomllib.loads(stripped_req):
            raise ValueError(str(req_path)+': reconcile unmanaged guardian_extra_policy first')
        generated_req=managed_top_level_toml(old_req,TSTART,TEND,req_block)
        parsed_req=tomllib.loads(generated_req)
        if parsed_req.get('guardian_extra_policy')!=req_value:
            raise ValueError(str(req_path)+': guardian_extra_policy must stay top-level in requirements.toml')
        return generated_req
    guard=None; mode=None; opencode_mode=None
    telepathica={'path':None,'before':None,'after':None}
    codex_requirements=None
    if args.install_requirements:
        # Elevated mode operates only on managed requirements.toml so sudo never
        # writes user home files and an unelevated failure leaves home untouched.
        put(managed_req,render_requirements(managed_req),mode=0o644)
        codex_requirements={'staged_path':str(staged_req),'managed_path':str(managed_req),'managed_in_sync':False}
    else:
        # Instruction files are chezmoi snapshots shared by every host, so they name
        # the policy by a home-relative path; an absolute one drifts per host.
        shared='~/.agents/authorization-policy.md'
        pointer='Read '+shared+' before provider delegation or remote writes; apply it alongside project gates.'
        statepath=home/'.agents/authorization-adapter-state.json'
        state=json.loads(statepath.read_text(encoding='utf-8')) if statepath.exists() else {}; nextstate={}
        def instruction(path,body):
            old=path.read_text(encoding='utf-8') if path.exists() else ''
            put(path,managed(old,START,END,body))
        guard=agent_guard_status(args.guard_bin,args.updater_state,fixture=home!=pathlib.Path.home().resolve())
        mode='full-access' if guard['current'] else 'auto'
        # OpenCode: installed is enough (see the comment on GUARDED_HARNESSES).
        opencode_mode='full-access' if guard['installed'] is not None else 'auto'
        for path in (home/'.telepathica/config.json',home/'.agent-mailbox/config.json'):
            if not path.exists(): continue
            old=read_exact(path)
            try: d=json.loads(old)
            except ValueError as e: raise ValueError(str(path)+': not valid JSON ('+e.__class__.__name__+')') from None
            before=d.get('t3_runtime_modes') if isinstance(d,dict) else None
            if not isinstance(d,dict) or not isinstance(before,(dict,type(None))):
                raise ValueError(str(path)+': reconcile a non-object config or t3_runtime_modes first')
            modes=d.setdefault('t3_runtime_modes',{})
            before=dict(before) if before is not None else None
            for harness in GUARDED_HARNESSES:
                plugged={'opencode':lambda:(home/OPENCODE_GUARD_PLUGIN).exists(),
                         'codex':lambda:codex_hooked(home),
                         'antigravity':lambda:antigravity_hooked(home,guard)}.get(harness,lambda:True)()
                modes[harness]=(opencode_mode if harness=='opencode' else mode) if plugged else 'auto'
            generated=json.dumps(d,indent=2)
            if '\r\n' in old: generated=generated.replace('\n','\r\n')
            put(path,generated); nobackup.add(path.resolve())
            telepathica={'path':str(path),'before':before,'after':dict(modes)}
            break
        codex_found=False
        for name in ('.codex','.codex-work'):
            root=home/name; path=root/'config.toml'
            if not path.exists(): continue
            codex_found=True
            old=read_exact(path)
            stripped=strip_toml_policy_block(old)
            if 'auto_review' in tomllib.loads(stripped):
                raise ValueError(str(path)+': reconcile unmanaged auto_review first')
            if stripped!=old:
                put(path,stripped)
            instruction(root/'AGENTS.md',pointer)
        if codex_found:
            put(staged_req,render_requirements(staged_req),mode=0o644)
            codex_requirements={'staged_path':str(staged_req),'managed_path':str(managed_req),'managed_in_sync':False}
        def section(title):
            if '## '+title+'\n\n' not in content: raise ValueError(str(policy)+': policy lacks section '+title+'; apply the matching policy first')
            return content.split('## '+title+'\n\n',1)[1].split('\n## ',1)[0].strip()
        # Claude's classifier reads allow entries as exceptions to its block rules;
        # each grant that should lift a default block goes here.
        allow='\n\n'.join(section(t) for t in ('Autonomous work','GitLab MR comments','Authorized company GLM review',"Royal's GitHub repositories",'Telepathica commands','Chezmoi rollout','Launch modes'))
        for name in ('.claude', '.claude-hub-personal'):
            root=home/name
            if not root.exists(): continue
            path=root/'settings.json'
            hub=name=='.claude-hub-personal'
            if hub:
                if not path.is_file(): continue
                if root.is_symlink() or path.is_symlink(): raise ValueError('refusing linked hub settings')
            d=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
            auto=d.setdefault('autoMode',{})
            saved=state.get(str(path.resolve()),{}); generated={}
            if hub and not saved:
                saved=copied_hub_policy(auto, state.get(str((home/'.claude/settings.json').resolve()),{}))
            for key,entry in [('environment','[shared-authorization-policy] '+content),('allow','[shared-authorization-policy] '+allow)]:
                values=auto.get(key,['$defaults'])
                if not isinstance(values,list) or any(not isinstance(v,str) for v in values): raise ValueError('autoMode string list expected')
                if '$defaults' not in values: raise ValueError(str(path)+': reconcile custom '+key+' without $defaults first')
                previous=saved.get(key)
                if previous is not None: values=[v for v in values if v!=previous]
                if key=='environment': values=[v for v in values if not any(r.match(v) for r in RETIRED_ENVIRONMENT)]
                if any(v.startswith('[shared-authorization-policy]') and v!=entry for v in values): raise ValueError('untracked generated Claude entry')
                if entry not in values: values.append(entry)
                auto[key]=values; generated[key]=entry
            nextstate[str(path.resolve())]=generated
            put(path,json.dumps(d,indent=2,ensure_ascii=False)+'\n')
            nobackup.add(path.resolve())
            if hub: continue
            # Claude sessions no longer import the whole policy (Royal, 7 Nov 2026,
            # move P0): the classifier keeps it in autoMode above. CLAUDE.md drops its
            # block only when it imports ~/AGENTS.md and that file (as planned here)
            # carries the pointer; otherwise the block holds the pointer itself.
            claude_md=root/'CLAUDE.md'
            old=claude_md.read_text(encoding='utf-8') if claude_md.exists() else ''
            agreement=(home/'AGENTS.md').resolve()
            agreed=planned[agreement][1] if agreement in planned else (read_exact(agreement) if agreement.exists() else '')
            if '@~/AGENTS.md' in old and pointer in agreed:
                put(claude_md,remove_block(old,START,END))
            else:
                instruction(claude_md,pointer)
        oc=home/'.config/opencode'
        if oc.exists():
            boundary=home/'.agents/opencode-worker-boundary.md'
            try:
                boundary_text = boundary.read_text(encoding='utf-8')
            except (OSError, UnicodeError):
                p.error(f'{boundary} is missing or unreadable. Apply the dotfiles boundary file with chezmoi first.')
            if not boundary_text.strip():
                p.error(f'{boundary} is empty. Apply the dotfiles boundary file with chezmoi first.')
            path=oc/'opencode.jsonc' if (oc/'opencode.jsonc').exists() else oc/'opencode.json'
            old=path.read_text(encoding='utf-8') if path.exists() else '{}\n'; clean=remove_block(old,JSTART,JEND)
            urls=('https://openrouter.ai/api/*','https://api.fireworks.ai/inference/*')
            if path.suffix=='.jsonc':
                basefile=oc/'opencode.json'
                base=json.loads(basefile.read_text(encoding='utf-8')) if basefile.exists() else {}
                if 'permission' in base or 'permissions' in base: raise ValueError('reconcile earlier JSON permission layer before generating JSONC permissions')
                if re.search(r'"(?:instructions|permission|permissions)"\s*:',clean): raise ValueError(str(path)+': reconcile existing JSONC instructions/permission first')
                pos=object_start(clean)
                fragment=json.dumps({'instructions':[boundary.as_posix()],'permission':{'webfetch':dict.fromkeys(urls,'ask')}},indent=2)[1:-1].strip()
                # Preserve exactly the whitespace outside our block.
                insertion='\n'+JSTART+'\n'+fragment+',\n'+JEND+'\n'
                put(path,clean[:pos+1]+insertion+clean[pos+1:])
            else:
                d=json.loads(old)
                if not isinstance(d, dict):
                    raise ValueError(str(path) + ': JSON object expected')
                raw = d.get('instructions', [])
                if not isinstance(raw, list) or any(not isinstance(v, str) for v in raw):
                    raise ValueError(str(path) + ': instructions string list expected')
                policy_target, boundary_target = policy.resolve(), boundary.resolve()
                boundary_entry = boundary.as_posix()
                existing = []
                for entry in raw:
                    target = managed_opencode_instruction(entry, home, (boundary_target, policy_target))
                    if target == boundary_target:
                        if boundary_entry not in existing:
                            existing.append(boundary_entry)
                    elif target is None:
                        existing.append(entry)
                if boundary_entry not in existing:
                    existing.append(boundary_entry)
                d['instructions'] = existing
                perm=d.setdefault('permission',{}); web=perm.setdefault('webfetch',{})
                if not isinstance(web,dict): raise ValueError('reconcile scalar webfetch permission first')
                for url in urls: web.setdefault(url,'ask')  # Preserve existing deny/ask/allow.
                put(path,json.dumps(d,indent=2,ensure_ascii=False)+'\n')
        put(statepath,json.dumps(nextstate,indent=2,ensure_ascii=False)+'\n')
    if args.apply:
        # Reject concurrent edits before writing any file. Each replacement is atomic;
        # the multi-file update is not a transaction. Rerun to finish interrupted installs.
        for path,(old,new) in planned.items():
            current=read_exact(path) if path.exists() else None
            if current!=old: raise ValueError(str(path)+': changed since preview')
        for path,(old,new) in planned.items():
            if path.exists() and path not in nobackup:
                backup=path.with_name(path.name+'.before-shared-authorization')
                if not backup.exists(): shutil.copy2(path,backup)
            atomic_write(path,new,old,mode=filemodes.get(path))
    if codex_requirements is not None:
        codex_requirements['managed_in_sync']=requirements_in_sync(managed_req,req_value)
    print(json.dumps({'policy_sha256':digest,'apply':args.apply,'changed_paths':[str(x) for x in planned],
                      'agent_guard':guard,'launch_mode':mode,'opencode_launch_mode':opencode_mode,'guarded_harnesses':list(GUARDED_HARNESSES),
                      'telepathica':telepathica,'codex_requirements':codex_requirements}))

if __name__=='__main__': main()
