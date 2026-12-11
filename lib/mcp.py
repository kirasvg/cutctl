"""A minimal Model Context Protocol server (stdio, JSON-RPC 2.0) exposing cutctl as tools.

Any MCP client (Claude Code, Codex, Gemini CLI, Cursor, ...) can call cutctl natively:
  claude mcp add cutctl -- uvx cutctl mcp
Each tool runs the matching CLI command and returns its output, so behaviour is identical
to the command line.
"""
import json
import os
import subprocess
import sys

from . import runtime, workspace

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(HERE, "studio")
PROTOCOL = "2024-11-05"
PRIMARY_PREFIX = runtime.NAME + "_"
LEGACY_PREFIX = "studio_"
# Older public prefixes stay callable but are never listed.
OLD_PREFIXES = tuple(dict.fromkeys(p for p in ("zoetro_", LEGACY_PREFIX) if p != PRIMARY_PREFIX))
# Seconds before a blocking CLI tool call is stopped, so the stdio server never hangs.
TIMEOUT = float(os.environ.get("STUDIO_MCP_TIMEOUT", "600"))

# The default tool list is the core editing loop. Small local models lose accuracy
# past about a dozen tools, and every listed schema costs context on every session.
CORE = ("guide", "perceive", "check", "operation_schema", "apply_batch", "undo", "render",
        "critic", "notes", "say", "deliver", "doctor", "job_start", "job_status")
PACKS = {
    "footage": ("sheet", "transcribe", "suggest", "teardown", "palette", "key", "next", "catalog", "song", "sounds"),
    "search": ("search", "observation_query", "visual_observe", "sound_events", "sound_events_score"),
    "shorts": ("shorts_propose", "shorts_select", "talk_cleanup"),
    "multicam": ("multicam_sync", "multicam_cut"),
    "resolve": ("resolve", "interchange", "execute", "import_otio"),
    "finish": ("gfx", "match_grade", "scopes", "plate", "track_plane", "speech_cleanup_audition", "proxy"),
    "ops": ("apply", "ids", "revision", "recover", "capabilities", "prune", "prune_execute",
            "job_result", "job_cancel"),
    "bench": ("bench_evidence", "bench_horizon_verify", "verdict_evidence", "flow_probe"),
}


def _s(desc):
    return {"type": "string", "description": desc}


TOOLS = {
    "studio_plate": ("Recover a still-camera background from observed unmasked frames; report and mark holes.",
                     {"file":_s("source video"),"start":{"type":"number"},"end":{"type":"number"},
                      "out_file":_s("plate PNG"),"samples":{"type":"integer"},"matte":_s("optional source-aligned PNG pattern")},["file","end","out_file"]),
    "studio_guide": ("Read cutctl's agent instructions (AGENTS.md). Call this first. With `topic`, read one of "
                     "the topic guides it lists (layers, sound, people, motion-graphics, editing, print-and-type, "
                     "motion-and-plates, recipes, review, protocol, scopes, move-canon). With `move`, read how to turn a person's note into a "
                     "change instead (quieter, bolder, retime, typeset, ...; 'all' for the whole moves guide).",
                     {"move": _s("optional: a move name or 'all'"), "topic": _s("optional: a guide name")}, []),
    "studio_notes": ("Read the person's review notes on an edit (frame ranges, regions, the shot and edit.json "
                     "pointers, nearby sounds, critic findings, stills), or reply to / resolve one after fixing it.",
                     {"edit": _s("edit.json path"), "resolve": {"type": "integer"}, "wontfix": {"type": "integer"},
                      "on": {"type": "integer", "description": "reply to this note without changing its status"},
                      "reply": _s("optional: what you changed or why not"), "all": {"type": "boolean"},
                      "agent_json": {"type": "boolean", "description": "versioned agent envelope"},
                      "brief": {"type": "boolean", "description": "at most 40 lines"},
                      "json": {"type": "boolean", "description": "legacy note array with additive todo"}}, ["edit"]),
    "studio_say": ("Tell the person watching the review page what you are doing on an edit. With `ask`, "
                   "ask them a question instead; the page shows it until they answer, and cutctl_notes "
                   "returns the answer.",
                   {"edit": _s("edit.json path"), "text": _s("one short sentence"),
                    "ask": {"type": "boolean"}, "note": {"type": "integer", "description": "optional: the note this is about (joins its thread)"}},
                   ["edit", "text"]),
    "studio_sounds": ("Browse the sound library (66 synthesised effects plus sample packs), optionally filtered; "
                      "with `audition`, render the matches back to back to a WAV plus a spectrogram sheet.",
                      {"query": _s("optional: name, group or description"),
                       "audition": _s("optional: output .wav path"),
                       "names": _s("optional: comma-separated sounds to audition"),
                       "key": _s("optional: tune tunable sounds, e.g. 'E minor'")}, []),
    "studio_catalog": ("Every effect, layer, transition, sound, font and key an edit.json can use.", {}, []),
    "studio_perceive": ("Analyse footage: shots, motion, people, attention, loudness, beat, transcript. Writes "
                        "footage.json and contact sheets.", {"files": {"type": "array", "items": {"type": "string"}},
                                                             "out": _s("project folder"), "visual_observations":{"type":"boolean"}, "language":_s("explicit locale for Apple"), "asr":{"type":"string","enum":["auto","apple","whisper"]}}, ["files", "out"]),
    "studio_next": ("Show the project's next step and what is missing.", {"edit": _s("edit or project directory")}, ["edit"]),
    "studio_song": ("Map bars, downbeats and energy sections with local Raea or Studio analysis.",
                    {"file": _s("audio file"), "out": _s("song map JSON"),
                     "bpm": {"type": "number"}, "anchor": {"type": "number"},
                     "beats_per_bar": {"type": "integer"}, "local": {"type": "boolean"}}, ["file", "out"]),
    "studio_deliver": ("Encode platform presets, cover and SRT from a finished export.",
                       {"file": _s("export with its Studio sidecar"), "out": _s("delivery directory"),
                        "presets": {"type": "array", "items": {"enum": ["reels", "tiktok", "shorts", "youtube", "whatsapp", "master"]}},
                        "whatsapp_mb": {"type": "integer"}, "cover_frame": {"type": "integer"}}, ["file", "out"]),
    "studio_check": ("Validate an edit.json and print its timeline; json:true includes the complete timing manifest.", {"edit": _s("path to edit.json"), "json": {"type":"boolean"}}, ["edit"]),
    "studio_render": ("Render an edit.json. Use stills first (e.g. '30,80,125') at scale 0.5.",
                      {"edit": _s("path"), "out": _s(".mp4 path, or a folder for stills"),
                       "scale": {"type": "number"}, "stills": _s("comma-separated edit frames"),
                       "draft": {"type": "boolean"}, "shots": _s("first-last shot numbers"),
                       "note": _s("revision changelog note")}, ["edit", "out"]),
    "studio_critic": ("Measure an export against a profile; returns the report.",
                      {"file": _s("video"), "out": _s("folder"), "profile": _s("hype | neutral | custom"),
                       "json": {"type":"boolean"}, "caption_pixel_audit": _s("explicit Studio caption sidecar, advisory"),
                       "bpm": {"type": "number"}, "platform": _s("tiktok | reels | shorts | any")}, ["file", "out"]),
    "studio_teardown": ("Measure reference videos; optionally save their style as a critic profile.",
                        {"files": {"type": "array", "items": {"type": "string"}}, "out": _s("folder"),
                         "profile": _s("profile name to save"), "motion":{"type":"boolean"},
                         "compare":_s("candidate video in motion mode or existing teardown JSON")}, ["files", "out"]),
    "studio_suggest": ("Cut-on-action points and match cuts between clips.",
                       {"files": {"type": "array", "items": {"type": "string"}}, "out": _s("folder"),
                        "bpm": {"type": "number"}}, ["files", "out"]),
    "studio_sheet": ("Numbered contact sheet of part of a video, to look closely.",
                     {"file": _s("video"), "out": _s("jpg path"), "start": {"type": "number"},
                      "end": {"type": "number"}, "step": {"type": "number"}}, ["file", "out"]),
    "studio_transcribe": ("Local Apple/Whisper ASR. install_assets explicitly activates/downloads Apple assets; omit file and supply language. Probes/inference never install.", {"file": _s("media"), "language": _s("explicit locale for Apple; auto uses Whisper"), "asr":{"type":"string","enum":["auto","apple","whisper"]}, "words":{"type":"boolean"}, "install_assets":{"type":"boolean"}},
                          []),
    "studio_palette": ("Main colours, OKLCH harmonies and readable text colours.", {"file": _s("video or image")},
                       ["file"]),
    "studio_key": ("Musical key of a song or soundtrack.", {"file": _s("audio or video")}, ["file"]),
    "studio_gfx": ("Render a raea React/TypeScript composition (.tsx) on the GPU with alpha and get a video layer "
                   "for it. Draw nothing behind the graphics.",
                   {"tsx": _s("composition .tsx"), "out": _s(".mov path"), "edit": _s("edit.json for size, fps "
                    "and a relative layer path"), "size": _s("override WxH"), "fps": {"type": "number"},
                    "frames": {"type": "integer"}, "composition": _s("composition ID")}, ["tsx", "out"]),
    "studio_resolve": ("Prepare an offline source-linked OTIO bundle, or send a render as a new Resolve timeline.",
                       {"edit": _s("edit.json"), "video": _s("full render for baked handoff"), "name": _s("baked timeline name"),
                        "otio_handoff": _s("new offline bundle directory")}, ["edit"]),
}

for name, desc, props, required in [
    ("ids", "Explicit deterministic identity migration; preview by default.", {"edit":_s("edit.json"),"write":{"type":"boolean"},"base_revision":_s("required when writing")}, ["edit"]),
    ("apply", "Guarded semantic operations; dry-run writes nothing.", {"edit":_s("document"),"operations":_s("ops JSON file"),"dry_run":{"type":"boolean"}}, ["edit","operations"]),
    ("undo", "Byte-exact guarded undo.", {"edit":_s("document"),"base_revision":_s("current digest"),"dry_run":{"type":"boolean"}}, ["edit","base_revision"]),
    ("revision", "Read exact document byte digest.", {"edit":_s("document")}, ["edit"]),
    ("recover", "Resolve prepared publication by document digest; refuses external conflicts.", {"edit":_s("document")}, ["edit"]),
    ("proxy", "Create explicit degraded preview proxy; originals for finals/eval.", {"file":_s("original"),"max_side":{"type":"integer","minimum":2},"cache":_s("optional cache")}, ["file","max_side"]),
    ("interchange", "Export strict source-linked OTIO subset; unsupported losses refuse.", {"edit":_s("cutctl edit"),"out":_s("new OTIO path")}, ["edit","out"]),
    ("execute", "Independent FFmpeg executor of original-source OTIO ranges.", {"edit":_s("source-linked OTIO"),"out":_s("new MP4 path")}, ["edit","out"]),
    ("capabilities", "Conservative experimental operation capabilities.", {}, []),
]:
    TOOLS["studio_"+name] = (desc, props, required)
TOOLS["studio_bench_evidence"]=("Collect frozen benchmark evidence with optional separate current revision review.",
    {"runs":{"type":"array","minItems":1,"maxItems":8,"items":{"type":"string"}},
     "review_edit":_s("edit with current Studio review"),"artifact":_s("matching reviewed render")},["runs"])
TOOLS["studio_bench_horizon_verify"]=("Verify a frozen editorial checkpoint or the final export.",
    {"freeze":_s("frozen task directory"),"work":_s("task workspace"),
     "checkpoint":{"type":"integer","minimum":1,"maximum":3}},["freeze","work"])
TOOLS["studio_speech_cleanup_audition"]=("Prepare private matched blind WAVs with the production FFT denoiser.",
    {"file":_s("short clean reference"),"out":_s("new audition directory")},["file","out"])
TOOLS["studio_shorts_propose"]=("Search a source-bound transcript for a literal phrase and save candidate excerpts.",
    {"file":_s("original media"),"transcript":_s("pinned transcript"),"query":_s("literal phrase"),
     "out":_s("fresh proposal JSON")},["file","transcript","query","out"])
TOOLS["studio_shorts_select"]=("Prepare a vertical draft edit from one explicitly chosen candidate.",
    {"file":_s("original media"),"transcript":_s("pinned transcript"),"proposals":_s("shortlist"),
     "id":_s("candidate ID"),"out":_s("new draft directory")},["file","transcript","proposals","id","out"])
TOOLS["studio_multicam_sync"]=("Measure consistent audio alignment of two local camera sources.",
    {"camera_a":_s("primary source"),"camera_b":_s("second source"),
     "start_frame":{"type":"integer"},"end_frame":{"type":"integer"},"out":_s("fresh sync JSON")},
    ["camera_a","camera_b","start_frame","end_frame","out"])
TOOLS["studio_multicam_cut"]=("Build an explicit two-camera draft from validated sync and cut instructions.",
    {"camera_a":_s("primary source"),"camera_b":_s("second source"),"sync_report":_s("sync JSON"),
     "cuts":_s("explicit cut list"),"out":_s("new bundle directory")},["camera_a","camera_b","sync_report","cuts","out"])
TOOLS["studio_track_plane"]=("Track a five-marker planar target in explicit workspace media; returns source-bound coordinates.",
    {"file":_s("short CFR source"),"reanchor":{"type":"array","maxItems":119,"items":{"type":"integer"}}},["file"])
TOOLS["studio_search"]=("Rank moments of a short workspace video proxy against a local image. Advisory image similarity.",
    {"source":_s("short video proxy"),"query":_s("local query image"),"model":_s("pinned vision model"),
     "stride":{"type":"integer","minimum":1,"maximum":300},
     "cache_embeddings":{"type":"boolean","description":"Opt in to one private local cached gallery"}},["source","query","model"])
TOOLS["studio_observation_query"]=("Query explicit digest-bound workspace observations, including transcript phrases.",
    {"index":_s("explicit index path"),"revision":_s("index SHA-256"),"label":_s("exact label"),
     "text":_s("literal phrase within a transcript segment"),
     "start":{"type":"number"},"end":{"type":"number"},"min_score":{"type":"number"},"limit":{"type":"integer"}},["index","revision"])
TOOLS["studio_verdict_evidence"]=("Read-only descriptive counts over explicit workspace notes stores. No private identifiers or authenticated acceptance.",
    {"notes":{"type":"array","minItems":1,"maxItems":100,"items":{"type":"string"}}},["notes"])
TOOLS["studio_import_otio"]=("Strict flat cut/PCM timeline-offset import into a new bundle; unknown constructs refuse with inventory. No application round-trip claim.", {"file":_s("local OTIO JSON"),"out":_s("new bundle directory"),"width":{"type":"integer"},"height":{"type":"integer"},"fps":{"type":"integer"},"target_lufs":{"type":"number"},"audio_policy":{"enum":["clip_fades"]}},["file","out","width","height","fps"])
TOOLS["studio_talk_cleanup"]=("Acoustic quiet-range proposals; explicit accepted IDs, derivative audition or guarded commit with byte undo. No semantic/filler approval.", {"edit":_s("plain source edit with IDs"),"out":_s("new proposal JSON"),"report":_s("prior proposal JSON"),"accept":{"type":"array","items":{"type":"string"}},"audition":_s("new preview directory"),"commit":{"type":"boolean"},"threshold":{"type":"number"},"minimum":{"type":"number"},"padding":{"type":"number"}},["edit"])
TOOLS["studio_check"][1]["json"] = {"type":"boolean"}
TOOLS["studio_critic"][1]["json"] = {"type":"boolean"}
TOOLS["studio_render"][1]["ci_preview"] = {"type":"boolean", "description":"bounded Core Image/Metal exposure experiment; draft/stills only"}
TOOLS["studio_render"][1]["graph"] = {"type":"boolean", "description":"experimental strict CPU grade/transform/grain subset"}
TOOLS["studio_render"][1]["preview_proxies"] = {"type":"array","items":{"type":"string"}}


TOOLS["studio_prune"]=("Read-only revision retention plan; execute separately with a saved plan. References/pins always protected.",
    {"edit":_s("edit.json"),"keep_last":{"type":"integer","minimum":0,"maximum":10000},"dry_run":{"type":"boolean","const":True}},["edit","dry_run"])
TOOLS["studio_prune_execute"]=("Explicit destructive execution of a saved revalidated prune plan, or resume its durable journal.",
 {"edit":_s("edit path"),"plan_file":_s("saved plan JSON"),"resume_id":_s("sha256 plan ID")},["edit"])
TOOLS["studio_doctor"]=("Core readiness; optional bounded hardware probes.",{"probe":{"type":"boolean"}},[])
TOOLS["studio_flow_probe"]=("Read-only experimental VT FRC configuration probe; no processing or quality claim.",{"width":{"type":"integer"},"height":{"type":"integer"}},[])
TOOLS["studio_visual_observe"]=("Bounded sampled advisory Vision aesthetics/raw feature distances. No editorial ranking or quality verdict. Requires files+out, or probe:true.",
    {"files":{"type":"array","items":{"type":"string"}},"out":_s("new report directory"),"samples":{"type":"integer"},"top_k":{"type":"integer"},"probe":{"type":"boolean"}},[])

TOOLS["studio_job_start"]=("Start durable local work; returns a job id immediately.",{"command":{"enum":["render","critic","perceive","deliver","bench_verify"]},"arguments":{"type":"object"}},["command","arguments"])
for action in ("status","cancel","result"):
    TOOLS["studio_job_"+action]=("Durable job "+action+"; results/logs are complete, never clipped.",{"job_id":{"type":"string"}},["job_id"])

# Discovery and inline request shape share the exact runtime registry.
from . import operation_registry
# The full operation schema is about 52 KB; list a small envelope and serve the rest on demand.
BATCH_ENVELOPE={'type':'object','required':['schema','base_revision','ops'],
    'description':'Call operation_schema for the exact op shapes. Wrong ops come back with error_path, allowed values and an example fix.',
    'properties':{'schema':{'const':operation_registry.VERSION},
                  'base_revision':{'type':'string','description':'revision digest from check or the last apply'},
                  'ops':{'type':'array','minItems':1,'items':{'type':'object','required':['op']}}}}
TOOLS['studio_apply_batch']=("Apply guarded edit operations atomically; dry_run previews without writing. "
    "Undo is byte-exact; open KEEP notes and unanswered questions block edits.",
    {'edit':_s('edit.json inside the workspace'),'batch':BATCH_ENVELOPE,'dry_run':{'type':'boolean'},
     'include_preview':{'type':'boolean','description':'also return the whole edited document'}},['edit','batch'])
TOOLS['studio_operation_schema']=("Read the complete registered operation schema and per-profile support conditions.",{},[])

TOOLS['studio_match_grade']=("Deterministic pinned RGB PNG shot-match proposal; needs human review, never applies an edit.",
    {'source':_s('explicit exported source sample PNG'),'reference':_s('explicit exported reference sample PNG'),
     'source_sha256':{'type':'string','pattern':'^[0-9a-f]{64}$'},'reference_sha256':{'type':'string','pattern':'^[0-9a-f]{64}$'},
     'domain':{'type':'string','enum':['encoded_rgb_v1']}},['source','reference','source_sha256','reference_sha256','domain'])

TOOLS['studio_scopes']=("Sampled 8-bit BT.709 waveform/parade/histogram/vector scopes; neutral signal observations, no quality verdict.",
    {"file":_s("source/export video"),"out":_s("new artifact directory"),"start":{"type":"number"},"duration":{"type":"number"},"fps":{"type":"number"},"max_side":{"type":"integer"},"assume_bt709":{"type":"string","enum":["limited","full"]},"role":{"type":"string","enum":["source","rendered","unknown"]}},['file','out'])
TOOLS['studio_sound_events']=("Bounded SoundAnalysis candidate windows/energy; explicit unknowns, no label-truth or asset downloads.",
    {'file':_s('local source'),'start':{'type':'number','minimum':0},'duration':{'type':'number','exclusiveMinimum':0,'maximum':300},'out':_s('new report JSON'),'labels_template':_s('new pending human-label template')},['file'])
TOOLS['studio_sound_events_score']=("Time-weighted temporal P/R only inside person-reviewed coverage; pending labels yield no metrics.",
    {'file':_s('report JSON'),'labels':_s('person-label JSON'),'out':_s('new score JSON')},['file','labels'])

def _args(name, a):
    cmd = name.replace("studio_", "")
    if cmd=='match_grade':
        required={'source','reference','source_sha256','reference_sha256','domain'}
        if set(a)!=required or any(not isinstance(a[k],str) for k in required):raise ValueError('match-grade requires exactly five string fields')
        return ['match-grade','--source-sha256',a['source_sha256'],'--reference-sha256',a['reference_sha256'],'--domain',a['domain'],'--',a['source'],a['reference']]
    if cmd=='scopes':
        allowed={'file','out','start','duration','fps','max_side','assume_bt709','role'}
        if set(a)-allowed:raise ValueError('Unknown scopes fields')
        out=['scopes']
        for key in ('out','start','duration','fps','max_side','assume_bt709','role'):
            if a.get(key) is not None:out+=['--'+key.replace('_','-'),str(a[key])]
        if not a.get('file') or not a.get('out'):raise ValueError('scopes requires file and out')
        return out+['--',a['file']]
    if cmd in ('sound_events','sound_events_score'):
        from pathlib import Path
        allowed={'file','start','duration','out','labels_template'} if cmd=='sound_events' else {'file','labels','out'}
        if set(a)-allowed or not isinstance(a.get('file'),str):raise ValueError('Unknown fields or invalid source path')
        for key in ('start','duration'):
            if key in a and type(a[key]) not in (int,float):raise ValueError(key+' must be numeric')
        out=[cmd.replace('_','-')]
        for key in (('start','duration','out','labels_template') if cmd=='sound_events' else ('labels','out')):
            if a.get(key) is not None:
                value=a[key]
                if key in ('out','labels_template','labels'):value=str(Path(value).expanduser().absolute())
                out+=['--'+key.replace('_','-'),str(value)]
        return out+['--',a['file']]
    if cmd=="prune_execute":
        if set(a)-{'edit','plan_file','resume_id'} or bool(a.get('plan_file'))==bool(a.get('resume_id')):raise ValueError('Choose plan_file or resume_id')
        if not isinstance(a.get('edit'),str) or not a['edit']:raise ValueError('edit must be a path')
        if a.get('plan_file'):
            from pathlib import Path
            flag=['--execute',str(Path(a['plan_file']).expanduser().absolute())]
        else:
            import re
            if not isinstance(a['resume_id'],str) or not re.fullmatch('sha256:[a-f0-9]{64}',a['resume_id']):raise ValueError('Invalid resume ID')
            flag=['--resume',a['resume_id']]
        return ['prune']+flag+['--',a['edit']]
    if cmd=="prune":
        if a.get('dry_run') is not True or set(a)-{'edit','keep_last','dry_run'}:raise ValueError('studio_prune requires dry_run:true and supports no execution fields')
        if not isinstance(a.get('edit'),str) or not a['edit']:raise ValueError('edit must be a nonempty path string')
        keep=a.get('keep_last',3)
        if type(keep) is not int or not 0<=keep<=10000:raise ValueError('keep_last must be an integer in 0..10000')
        return ['prune','--dry-run','--keep-last',str(keep),'--',a['edit']]
    if cmd in ("proxy", "interchange", "execute"):
        out = [cmd,a["file"] if cmd=="proxy" else a["edit"]]
        for key in ("out", "max_side", "cache"):
            if a.get(key) is not None: out += ["--"+key.replace("_","-"),str(a[key])]
        return out
    if cmd in ("ids", "apply", "undo", "capabilities", "revision", "recover"):
        out = [cmd] + ([a["edit"]] if "edit" in a else [])
        if cmd == "apply": out.append(a["operations"])
        if a.get("base_revision"): out += ["--base-revision", a["base_revision"]]
        for key in ("write", "dry_run"):
            if a.get(key): out += ["--"+key.replace("_","-")]
        return out
    if cmd=="plate":
        out=["plate",a['file'],"--in",str(a.get('start',0)),"--out",str(a['end']),"--out-file",a['out_file']]
        for key in ('samples','matte'):
            if a.get(key) is not None:out += ['--'+key,str(a[key])]
        return out
    if cmd=='flow_probe':
        if set(a)-{'width','height'}:raise ValueError('Unknown flow probe fields')
        return ['flow-probe']+sum((['--'+k,str(a[k])] for k in ('width','height') if k in a),[])
    if cmd=='visual_observe':
        from pathlib import Path
        if a.get('probe'):
            if a.get('files') or a.get('out'):raise ValueError('Visual probe cannot combine with files/out')
            return ['visual-observe','--probe']
        if not a.get('files') or not a.get('out'):raise ValueError('Visual observations require files and out')
        out=['visual-observe','--out',str(Path(a['out']).expanduser().absolute())]
        for key in ('samples','top_k'):
            if a.get(key) is not None:out+=['--'+key.replace('_','-'),str(a[key])]
        return out+['--',*a['files']]
    if cmd in ("perceive", "teardown", "suggest"):
        if cmd == "teardown" and a.get("motion"):
            if set(a) - {"files", "out", "motion", "compare"}:
                raise ValueError("Motion mode accepts only reference, destination and optional candidate")
            out = ["teardown", "--motion", "--out", a["out"]]
            if a.get("compare"):
                out += ["--compare", a["compare"]]
            return out+["--",*a["files"]]
        out = [cmd] + list(a["files"]) + ["--out", a["out"]]
        if cmd == "teardown" and a.get("compare"):
            out += ["--compare", a["compare"]]
        for k in ("profile", "bpm"):
            if a.get(k) is not None:
                out += ["--" + k, str(a[k])]
        if cmd=='perceive':
            if a.get('visual_observations'):out+=['--visual-observations']
            if a.get('asr') is not None:
                if a['asr'] not in ('auto','apple','whisper'):raise ValueError('Invalid ASR backend')
                out+=['--asr',a['asr']]
            if a.get('language') is not None:out+=['--language',a['language']]
        return out
    if cmd in ("check", "next"):
        return [cmd, a["edit"]] + (["--json"] if a.get("json") else [])
    if cmd == "notes":
        out = ["notes", a["edit"]]
        for key in ("resolve", "wontfix", "on"):
            if a.get(key) is not None:
                out += ["--" + key, str(a[key])]
        if a.get("reply"):
            out += ["--reply=" + a["reply"]]
        if a.get("all"):
            out += ["--all"]
        for key in ("json", "agent_json", "brief"):
            if a.get(key):
                out += ["--" + key.replace("_", "-")]
        return out
    if cmd == "say":
        return ["say"] + (["--ask"] if a.get("ask") else []) + \
            (["--note", str(a["note"])] if a.get("note") is not None else []) + ["--", a["edit"], a["text"]]
    if cmd == "sounds":
        out = ["sounds"]
        for key in ("audition", "names", "key"):
            if a.get(key):
                out += ["--" + key + "=" + str(a[key])]
        return out + (["--", a["query"]] if a.get("query") else [])
    if cmd in ("deliver", "song"):
        out = [cmd, a["file"], "--out", a["out"]]
        for key in ("whatsapp_mb", "cover_frame", "bpm", "anchor", "beats_per_bar"):
            if a.get(key) is not None:
                out += ["--" + key.replace("_", "-"), str(a[key])]
        for preset in a.get("presets", []):
            out += ["--preset", preset]
        if a.get("local"):
            out += ["--local"]
        return out
    if cmd == "import_otio":
        out=["import-otio",a["file"]]
        for key in ("out","width","height","fps","target_lufs","audio_policy"):
            if a.get(key) is not None:out += ["--"+key.replace("_","-"),str(a[key])]
        return out
    if cmd == "talk_cleanup":
        out=["talk-cleanup",a["edit"]]
        for key in ("out","report","audition","threshold","minimum","padding"):
            if a.get(key) is not None:out += ["--"+key,str(a[key])]
        for identity in a.get("accept",[]):out += ["--accept",identity]
        if a.get("commit"):out += ["--commit"]
        return out
    if cmd == "render":
        out = ["render", a["edit"], "--out", a["out"]]
        if a.get("scale"):
            out += ["--scale", str(a["scale"])]
        for key in ("stills", "shots", "note"):
            if a.get(key) is not None:
                out += ["--" + key + "=" + str(a[key])]
        if a.get("draft"):
            out += ["--draft"]
        if a.get("graph"):out += ["--graph"]
        if a.get("ci_preview"):out += ["--ci-preview"]
        for manifest in a.get("preview_proxies",[]):out += ["--preview-proxy",manifest]
        return out
    if cmd == "critic":
        out = ["critic", a["file"], "--out", a["out"]]
        if a.get("json"): out.append("--json")
        for k in ("profile", "bpm", "platform", "caption_pixel_audit"):
            if a.get(k) is not None:
                out += ["--" + k.replace("_", "-"), str(a[k])]
        return out
    if cmd == "sheet":
        out = ["sheet", a["file"], "--out", a["out"]]
        for k in ("start", "end", "step"):
            if a.get(k) is not None:
                out += ["--" + k, str(a[k])]
        return out
    if cmd == "transcribe":
        out=['transcribe']
        if a.get('asr') is not None:
            if a['asr'] not in ('auto','apple','whisper'):raise ValueError('Invalid ASR backend')
            out+=['--asr',a['asr']]
        if a.get('language') is not None:out+=['--language',a['language']]
        if a.get('words'):out+=['--words']
        if a.get('install_assets'):
            if a.get('file') or a.get('words') or a.get('asr')=='whisper':raise ValueError('Asset activation cannot combine with file/words/whisper')
            return out+['--install-assets']
        if not a.get('file'):raise ValueError('Transcription requires file, or explicit install_assets')
        return out+['--',a['file']]
    if cmd in ("palette", "key"):
        return [cmd, a["file"]]
    if cmd == "resolve":
        if a.get("otio_handoff"):
            if set(a) != {"edit", "otio_handoff"}:
                raise ValueError("Offline handoff accepts only edit and otio_handoff")
            return ["resolve", "--otio-handoff", a["otio_handoff"], "--", a["edit"]]
        if not a.get("video"):
            raise ValueError("Supply video for baked handoff or otio_handoff for offline handoff")
        return ["resolve", "--video", a["video"]] + (["--name=" + a["name"]] if a.get("name") else []) + ["--", a["edit"]]
    if cmd == "gfx":
        out = ["gfx", a["tsx"], "--out", a["out"]]
        for key in ("edit", "size", "fps", "frames", "composition"):
            if a.get(key) is not None:
                out += ["--" + key, str(a[key])]
        return out
    if cmd == "catalog":
        return ["catalog"]
    raise ValueError(name)


def _registry_name(name):
    if isinstance(name, str):
        for prefix in (PRIMARY_PREFIX,) + OLD_PREFIXES:
            if name.startswith(prefix):
                return LEGACY_PREFIX + name[len(prefix):]
    return name


def selection(full=False, packs=()):
    """Short tool names to list: the core loop, plus packs, or everything."""
    if full:
        return [name[len(LEGACY_PREFIX):] for name in TOOLS]
    unknown = sorted(set(packs) - set(PACKS))
    if unknown:
        raise ValueError("unknown tool pack %s; choose from %s" % (", ".join(unknown), ", ".join(PACKS)))
    chosen = list(CORE)
    for pack in packs:
        chosen += [name for name in PACKS[pack] if name not in chosen]
    return chosen


def _listed_tools(*, confined, full=True, packs=()):
    rows = []
    for short in selection(full, packs):
        if short == "gfx" and confined:
            continue
        description, properties, required = TOOLS[LEGACY_PREFIX + short]
        schema = {"type": "object", "properties": properties, "required": required}
        rows.append({"name": PRIMARY_PREFIX + short, "description": description, "inputSchema": schema})
    return rows


def call(name, a):
    name = _registry_name(name)
    if name in ('studio_multicam_sync', 'studio_multicam_cut'):
        from . import multicam, shorts
        measuring = name == 'studio_multicam_sync'
        keys = ('camera_a','camera_b','start_frame','end_frame','out') if measuring else (
            'camera_a','camera_b','sync_report','cuts','out')
        if set(a) != set(keys):
            raise ValueError('Supply both sources and the required multicam inputs')
        result = shorts.response(multicam.sync if measuring else multicam.cut, *(a[key] for key in keys))
        return json.dumps(result, allow_nan=False), result['status'] == 'refused'
    if name in ('studio_shorts_propose', 'studio_shorts_select'):
        from . import shorts
        planning = name == 'studio_shorts_propose'
        keys = ('file','transcript','query','out') if planning else ('file','transcript','proposals','id','out')
        if set(a) != set(keys) or any(not isinstance(a[key],str) for key in keys):
            raise ValueError('Supply the required shorts paths and query or explicit candidate')
        action = shorts.save_plan if planning else shorts.select
        result = shorts.response(action, *(a[key] for key in keys))
        return json.dumps(result, ensure_ascii=False, allow_nan=False), result['status'] == 'refused'
    if name=='studio_bench_horizon_verify':
        from . import bench_horizon
        try:
            if set(a) - {"freeze", "work", "checkpoint"}:
                raise ValueError("Supply freeze, work and optional checkpoint")
            result = bench_horizon.verify(a["freeze"], a["work"], a.get("checkpoint"))
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            return json.dumps({"status":"refused","message":str(exc)[:500]}), True
        return json.dumps(result, allow_nan=False), False
    if name=='studio_bench_evidence':
        from . import bench_evidence
        if set(a)-{'runs','review_edit','artifact'} or 'runs' not in a:
            raise ValueError('Supply run directories and optional paired review edit/artifact')
        result = bench_evidence.response(**a)
        return json.dumps(result, allow_nan=False), result['status'] != 'collected'
    if name=='studio_speech_cleanup_audition':
        from . import speech_cleanup_audition
        if set(a) != {'file','out'} or any(not isinstance(value,str) for value in a.values()):
            raise ValueError('Supply the clean reference and a new audition directory')
        result = speech_cleanup_audition.response(a['file'], a['out'])
        return json.dumps(result, allow_nan=False), result['status'] != 'prepared'
    if name=='studio_track_plane':
        from . import planar_track
        if set(a)-{'file','reanchor'} or not isinstance(a.get('file'),str):
            raise ValueError('Supply a source file and optional re-anchor frames')
        result = planar_track.response(a['file'], a.get('reanchor', ()))
        return json.dumps(result, allow_nan=False), result['status'] != 'ok'
    if name=='studio_search':
        from . import visual_search
        if set(a)-{'source','query','model','stride','cache_embeddings'} or any(not isinstance(a.get(k),str) for k in ('source','query','model')):
            raise ValueError('Supply explicit source, query and model paths, plus optional stride')
        result=visual_search.response(**a)
        return json.dumps(result,allow_nan=False),result['status']=='refused'
    if name=='studio_observation_query':
        from . import observation_index as obs
        if set(a)-{'index','revision','label','start','end','min_score','limit','text'} or not isinstance(a.get('index'),str) or 'revision' not in a:
            raise ValueError('Supply explicit index and revision, plus optional query filters')
        args=dict(a);args['path']=args.pop('index')
        result=obs.response(obs.query,**args)
        return json.dumps(result,allow_nan=False),result['status']=='refused'
    if name=='studio_verdict_evidence':
        from . import verdict_evidence
        result=verdict_evidence.public_report(a.get('notes') if set(a)=={'notes'} else None)
        return json.dumps(result,allow_nan=False),result['status']=='refused'
    if name=='studio_operation_schema':return json.dumps(operation_registry.discovery()),False
    if name=='studio_apply_batch':
        from . import ops,diagnostics as D
        if set(a)-{'edit','batch','dry_run','include_preview'} or not isinstance(a.get('edit'),str) or type(a.get('dry_run',False)) is not bool:
            raise ValueError('Expected edit, batch and optional boolean dry_run / include_preview')
        if not isinstance(a.get('batch'),dict) or a['batch'].get('schema')!=operation_registry.VERSION:
            raise ValueError('apply_batch needs batch.schema "%s"; call operation_schema for the op shapes'%operation_registry.VERSION)
        try:data=ops.apply(a['edit'],a['batch'],a.get('dry_run',False))
        except (ValueError,OSError,KeyError,TypeError) as exc:
            finding=D.finding(getattr(exc,'code','operation.invalid'),str(exc))
            if getattr(exc,'repair',None):finding['repair']=exc.repair
            data=D.envelope(a['edit'],findings=[finding])
        if not a.get('include_preview'):data.pop('document_preview',None)  # the whole document is rarely needed
        return json.dumps(data),data['status']=='error'
    if name.startswith("studio_job_"):
        from . import jobs
        if name=="studio_job_start":data=jobs.start(a["command"],a["arguments"])
        else:data=getattr(jobs,name[len("studio_job_"):])(a["job_id"])
        return json.dumps(data),data.get("state") in ("failed","interrupted")
    if name=="studio_doctor":
        from . import doctor
        data=doctor.report(bool(a.get("probe")))
        return json.dumps(data),data["status"]=="error"

    if name == "studio_guide":
        if (a or {}).get("move"):
            from . import guide
            t = guide.get(None if a["move"] == "all" else a["move"])
            return (t, False) if t else ("no move '%s'; choose from %s" % (a["move"], guide.moves()), True)
        topic = (a or {}).get("topic")
        if topic:
            topics = sorted(f[:-3] for f in os.listdir(os.path.join(HERE, "guides")) if f.endswith(".md"))
            if topic not in topics:
                return "no guide '%s'; choose from %s" % (topic, topics), True
            with open(os.path.join(HERE, "guides", topic + ".md")) as f:
                return f.read(), False
        with open(os.path.join(HERE, "AGENTS.md")) as f:
            return f.read(), False
    try:
        r = subprocess.run([sys.executable,EXE] + _args(name, a or {}), capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        short = name[len(LEGACY_PREFIX):]
        return json.dumps({"status": "timeout", "tool": PRIMARY_PREFIX + short, "seconds": TIMEOUT,
                           "message": "Stopped after %g s so the server stays responsive. Run long work as a job: "
                                      "%sjob_start with command render, critic, perceive or deliver, then poll %sjob_status."
                                      % (TIMEOUT, PRIMARY_PREFIX, PRIMARY_PREFIX)}), True
    if name=='studio_render' and r.returncode==0:
        receipt=json.loads(r.stdout)
        warnings=[line for line in r.stderr.splitlines() if line.startswith('WARN ')]
        if warnings:receipt['cli_warnings']=warnings
        return json.dumps(receipt),False  # complete JSON; never corrupt it with stderr/progress
    if name in ('studio_import_otio','studio_talk_cleanup','studio_check','studio_prune','studio_prune_execute','studio_apply','studio_capabilities','studio_sound_events','studio_sound_events_score') or (name=='studio_notes' and (a or {}).get('agent_json') and r.returncode==0) or (name=='studio_critic' and (a or {}).get('json')):return r.stdout,r.returncode!=0  # complete JSON plans/manifests, never clipped
    text = (r.stdout or "") + (("\n[stderr]\n" + r.stderr[-4000:]) if r.stderr.strip() else "")
    return text[-60000:], r.returncode != 0


def serve(inp=sys.stdin, out=sys.stdout, full=None, packs=None):
    if full is None:
        full = os.environ.get("STUDIO_MCP_TOOLS", "") == "full"
    if packs is None:
        packs = [p for p in os.environ.get("STUDIO_MCP_PACKS", "").split(",") if p]
    selection(full, packs)  # refuse an unknown pack before the client connects
    def send(obj):
        out.write(json.dumps(obj) + "\n")
        out.flush()

    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:  # notification (e.g. notifications/initialized)
            continue
        try:
            if method == "initialize":
                res = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                       "serverInfo": {"name": runtime.NAME, "version": runtime.VERSION}}
            elif method == "tools/list":
                res = {"tools": _listed_tools(confined=workspace.active() is not None, full=full, packs=packs)}
            elif method == "tools/call":
                p = msg.get("params", {})
                if not isinstance(p.get("name"), str) or _registry_name(p["name"]) not in TOOLS:
                    raise ValueError("unknown tool %s" % p.get("name"))
                text, is_err = call(p["name"], p.get("arguments") or {})
                res = {"content": [{"type": "text", "text": text}], "isError": is_err}
            elif method == "ping":
                res = {}
            else:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}})
                continue
            send({"jsonrpc": "2.0", "id": mid, "result": res})
        except Exception as ex:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": str(ex)}})
