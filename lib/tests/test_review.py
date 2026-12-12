"""Review notes and the review server, against a tiny rendered edit."""
import http.client
import json
import os
import threading

from .. import activity, notes, revisions, spec


def _edit(path):
    E = {"canvas": {"width": 64, "height": 112, "fps": 25}, "seed": 1,
         "shots": [{"name": "red", "frames": 10, "background": {"color": "#c03030"},
                    "layers": [{"type": "text", "text": "HELLO", "size": 0.08, "at": [0.5, 0.3], "color": "#ffffff"}]},
                   {"name": "blue", "frames": 10, "background": {"color": "#3040c0"}}],
         "audio": {"sfx": [{"type": "pop", "shot": "blue", "frame": 2}]}}
    with open(path, "w") as f:
        json.dump(E, f)


def partial_context_check(tmp, check):
    """A real single-shot draft must not borrow cues from omitted shots."""
    from pathlib import Path
    folder = Path(tmp) / "partial-note-context"
    folder.mkdir(exist_ok=True)
    edit = folder / "partial.edit.json"
    _edit(str(edit))
    E = json.loads(edit.read_text())
    E["audio"]["sfx"].insert(0, {"type": "snap", "shot": "red", "frame": 2})
    edit.write_text(json.dumps(E))
    revisions.render_edit(spec.load(str(edit)), str(edit), str(folder / "draft.mp4"),
                          1.0, (2, 2), True, "blue only", workers=1)
    revision = notes.revisions(edit)[-1]
    note = notes.add(edit, "the pop is buried", 1, 4, kind="sound")
    initial = [cue["pointer"] for cue in note["context"]["sfx_near"]]
    # A cue with no shot still starts at frame 0 in the context contract.
    E["audio"]["sfx"].append({"type": "pop", "frame": 1})
    edit.write_text(json.dumps(E))
    current = notes.context(edit, revision, 1, 4)
    payload = notes.agent_view(edit, [note])
    todo = payload["notes"][0]["todo"]
    summary = notes.brief(edit, [note])
    return check("notes agent: partial drafts exclude omitted-shot cues and retain shotless cues",
                 [s["name"] for s in notes.sidecar(revision["file"])["shots"]] == ["blue"]
                 and initial == ["audio.sfx[1]"]
                 and [c["pointer"] for c in current["sfx_near"]] == ["audio.sfx[1]", "audio.sfx[2]"]
                 and current["sfx_near"][1]["at_s"] == 0.04
                 and "audio.sfx[0]" not in todo["pointers"]
                 and "audio.sfx[1]" in todo["pointers"] and "audio.sfx[2]" in todo["pointers"]
                 and "audio.sfx[0]" not in summary and "audio.sfx[1]" in summary,
                 "blue-only render; nearby indices [1], then [1, 2] with shotless cue; no omitted-shot pointer in agent/brief")


def agent_checks(tmp, check):
    """Socket-free contract checks, also run by the full review selftest."""
    import copy
    from pathlib import Path
    import shlex
    import subprocess
    from .. import guide, mcp
    import jsonschema
    root = Path(tmp) / 'agent-notes'
    root.mkdir(exist_ok=True)
    edit = root / "a 'quoted' $(touch SHOULD_NOT_EXIST).edit.json"
    _edit(str(edit))
    E = json.loads(edit.read_text())
    E.update(bpm=150, platform='reels', profile='hype')
    edit.write_text(json.dumps(E))
    video = root / 'render.mp4'
    video.write_bytes(b'fixture: only state is read')
    side = {'shots': [{'name':'red','start':0,'frames':10}, {'name':'blue','start':10,'frames':10}]}
    Path(str(video)+'.studio.json').write_text(json.dumps(side))
    edit.with_name('.'+edit.name+'.revisions.json').write_text(json.dumps([
        {'version':1,'file':str(video),'status':'complete'}]))
    base = {'id':1,'text':'shutters are buried, make them louder','status':'open','revision':1,
            'kind':'sound','intent':'change','frames':[11,14], 'region':None,
            'anchor':{'shot':'blue','shot_frames':[1,4]}, 'context':{'historic':'preserve'}, 'thread':[]}
    rows = [dict(copy.deepcopy(base),id=i) for i in range(1,6)]
    keep = dict(copy.deepcopy(base),id=6,intent='keep')
    rows.append(keep)
    store, _ = notes.paths(edit)
    store.write_text(json.dumps({'schema':notes.SCHEMA,'notes':rows}))
    before = store.read_text()
    payload = notes.agent_view(edit)
    schema = json.loads((Path(__file__).resolve().parents[2]/'schemas'/'notes.schema.json').read_text())
    jsonschema.Draft7Validator.check_schema(schema)
    jsonschema.validate(payload,schema)
    ok = check('notes agent: versioned envelope validates against JSON Schema draft-07',
               payload['schema']==notes.AGENT_SCHEMA and len(payload['notes'])==6, '6 notes, validated')
    todo = payload['notes'][0]['todo']
    ok &= check('notes agent: sound suggestions are advisory with matched evidence',
                any(m['move']=='resound' and 'buried' in m['matched_words'] and m['advisory'] for m in todo['suggested_moves'])
                and guide.suggest('do not make the shutters louder')==[] and guide.suggest('not too dark')==[]
                and guide.suggest('please consider the next scene')==[], todo['suggested_moves'])
    for c in todo['verify'] + [todo['resolve']]:
        assert shlex.split(c['command'])==c['argv']
    critic_argv = todo['verify'][-1]['argv']
    ok &= check('notes agent: exact commands preserve shell metacharacters and critic settings',
                str(edit.resolve()) in todo['verify'][0]['argv'] and '--note' in todo['verify'][2]['argv']
                and critic_argv[-6:]==['--profile','hype','--bpm','150','--platform','reels']
                and todo['resolve']['requires_reply'] and 'Never run automatically' in todo['resolve']['when'],
                'shlex roundtrip; profile/BPM/platform; conditional reply')
    kept = payload['notes'][-1]['todo']
    ok &= check('notes agent: KEEP never actionable, closed notes do not have verification commands',
                not kept['actionable'] and not kept['pointers'] and not kept['verify'] and kept['resolve'] is None
                and not notes.agent_view(edit,[dict(base,status='resolved')])['notes'][0]['todo']['actionable'], 'protected')
    stale = dict(copy.deepcopy(base),anchor={'shot':'gone','shot_frames':[1,4]})
    unmapped = notes.agent_view(edit,[stale])['notes'][0]['todo']
    ok &= check('notes agent: stale anchors do not emit candidate pointers or edit commands',
                unmapped['mapping']=='unmapped' and not unmapped['actionable'] and not unmapped['pointers'] and not unmapped['verify'], unmapped['mapping_message'])
    no_rev = root/'empty.edit.json'
    _edit(str(no_rev))
    empty = notes.agent_view(no_rev)
    jsonschema.validate(empty,schema)
    ok &= check('notes agent: no render/no notes and KEEP-only have no next action',
                empty['latest_revision'] is None and empty['next_command'] is None
                and notes.agent_view(edit,[keep])['next_command'] is None, 'empty and KEEP-only')
    brief = notes.brief(edit,rows[:5])
    long_rows = [dict(copy.deepcopy(base),id=i,text=('long\nmultiline '*200)) for i in range(1,100)]
    crowded = notes.brief(edit,long_rows)
    ok &= check('notes agent: brief is bounded and names omissions, including multiline text',
                len(brief.splitlines())<=40 and brief.count('Note ')==5 and len(crowded.splitlines())<=40
                and 'OMITTED:' in crowded, '%d / %d lines'%(len(brief.splitlines()),len(crowded.splitlines())))
    qs = [{'id':i,'text':'question\nwith more detail','answer':None} for i in range(1,21)]
    store.write_text(json.dumps({'schema':notes.SCHEMA,'notes':rows,'asks':qs}))
    waiting = notes.agent_view(edit)
    crowded_keep = notes.brief(edit,[dict(keep,id=i) for i in range(1,100)])
    ok &= check('notes agent: unanswered questions block edits and omissions name KEEP/questions',
                not any(n['todo']['actionable'] for n in waiting['notes']) and waiting['questions']==qs
                and '--agent-json' in waiting['next_command'] and '99 KEEP protections; 20 unanswered questions' in crowded_keep
                and 'OMITTED:' in crowded_keep and len(crowded_keep.splitlines())<=40, 'wait; KEEP/question counts retained')
    store.write_text(before)
    cli = lambda flag: subprocess.run([str(Path(__file__).resolve().parents[2]/'studio'),'notes',str(edit),flag],capture_output=True,text=True,check=True).stdout
    legacy = json.loads(cli('--json'))
    envelope = json.loads(cli('--agent-json'))
    jsonschema.validate(envelope,schema)
    ok &= check('notes agent: real CLI preserves array JSON and exposes envelope/brief',
                isinstance(legacy,list) and legacy[0]['context']=={'historic':'preserve'} and 'todo' in legacy[0]
                and envelope['notes']==legacy and len(cli('--brief').splitlines())<=40
                and store.read_text()==before, 'CLI read-only and schema valid')
    ok &= check('notes agent: MCP preserves default and forwards all note output modes',
                mcp._args('studio_notes',{'edit':str(edit)})==['notes',str(edit)]
                and mcp._args('studio_notes',{'edit':str(edit),'agent_json':True})[-1]=='--agent-json'
                and mcp._args('studio_notes',{'edit':str(edit),'brief':True})[-1]=='--brief'
                and mcp._args('studio_notes',{'edit':str(edit),'json':True})[-1]=='--json', 'default / json / agent_json / brief')
    invalid = copy.deepcopy(payload)
    invalid['notes'][-1]['todo']['actionable']=True
    rejected = False
    try:
        jsonschema.validate(invalid,schema)
    except jsonschema.ValidationError:
        rejected=True
    ok &= check('notes agent: schema rejects an actionable KEEP note',rejected,'negative schema case')
    ok &= partial_context_check(tmp, check)
    return ok


def run(tmp, check):
    ok = agent_checks(tmp, check)
    folder = os.path.join(tmp, "review")
    os.makedirs(folder, exist_ok=True)
    edit = os.path.join(folder, "tiny.edit.json")
    _edit(edit)
    E = spec.load(edit)
    revisions.render_edit(E, edit, os.path.join(folder, "out", "v.mp4"), 1.0, None, True, "first")
    n = notes.add(edit, "pop is late", 9, 14, [0.1, 0.2, 0.8, 0.2], "sound")
    ctx = n["context"]
    names = [s["name"] for s in ctx["shots"]]
    ok &= check("notes: a range across a cut names both shots, their edit.json pointers, layers and cues",
                names == ["red", "blue"] and ctx["shots"][0]["pointer"] == "shots[0]"
                and ctx["shots"][0]["layers"][0]["pointer"] == "shots[0].layers[0]"
                and ctx["sfx_near"] and ctx["sfx_near"][0]["pointer"] == "audio.sfx[0]"
                and n["anchor"]["shot"] == "blue" and os.path.isfile(n["still"]) and os.path.isfile(n["crop"]),
                "%s, anchored to %s" % (names, n["anchor"]))
    side = {"shots": [{"name": "intro", "start": 0, "frames": 5}, {"name": "red", "start": 5, "frames": 10},
                      {"name": "blue", "start": 15, "frames": 10}]}
    moved, why = notes.remap(n, side)
    gone, why2 = notes.remap(n, {"shots": [{"name": "red", "start": 0, "frames": 10}]})
    ok &= check("notes: anchored to their shot, so a retimed revision moves them with it",
                moved == [14, 19] and gone is None and "no longer" in why2, "%s; %s" % (moved, why2))
    upd = notes.update(edit, n["id"], "resolved", "moved the pop two frames earlier")
    md = notes.markdown(edit, notes.load(edit))
    ok &= check("notes: resolving records the revision and the reply; the agent view lists pointers",
                upd["resolved_in"] == 1 and upd["thread"][0]["text"].startswith("moved")
                and "shots[0].layers[0]" in md and "audio.sfx[0]" in md, "resolved in v%s" % upd["resolved_in"])

    from .. import review
    from http.server import ThreadingHTTPServer
    server = ThreadingHTTPServer(("127.0.0.1", 0), review.Handler)
    server.daemon_threads = True
    server.state = review.State([folder])
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def req(method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        h = {"Host": "127.0.0.1:%d" % port}
        h.update(headers or {})
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    try:
        st, _, data = req("GET", "/api/edits")
        key = json.loads(data)["edits"][0]
        q = "edit=" + key
        st1, h1, d1 = req("GET", "/media/video?%s&v=1" % q, headers={"Range": "bytes=10-109"})
        size = os.path.getsize(notes.revisions(edit)[-1]["file"])
        ok &= check("review server: video seeks with byte ranges",
                    st1 == 206 and len(d1) == 100 and h1.get("Content-Range") == "bytes 10-109/%d" % size, h1.get("Content-Range"))
        body = {"edit": key, "text": "flash too long", "frames": [3, 3]}
        bad1, _, _ = req("POST", "/api/notes", body, {"Content-Type": "application/json"})
        bad2, _, _ = req("POST", "/api/notes", body, {"Content-Type": "application/json", "X-Studio": "1",
                                                       "Host": "evil.example:%d" % port})
        good, _, made = req("POST", "/api/notes", body, {"Content-Type": "application/json", "X-Studio": "1"})
        ok &= check("review server: writes need the page's header and a local Host",
                    (bad1, bad2, good) == (403, 403, 200) and json.loads(made)["id"] == 2, (bad1, bad2, good))
        st2, _, state = req("GET", "/api/state?" + q)
        state = json.loads(state)
        st3, _, peaks = req("GET", "/api/peaks?%s&v=1" % q)
        ok &= check("review server: state carries revisions, shots, cues, notes; waveforms per stem",
                    st2 == 200 and state["revisions"][0]["shots"][1]["name"] == "blue" and len(state["notes"]) == 2
                    and "sfx" in json.loads(peaks), sorted(json.loads(peaks)))
        activity.emit("say", folder=folder, text="hello from the test")
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/api/events?" + q, headers={"Host": "127.0.0.1:%d" % port})
        r = c.getresponse()
        first = b""
        while b"\n\n" not in first:
            first += r.read1(4096) if hasattr(r, "read1") else r.read(1)
        c.close()
        ok &= check("review server: the live stream starts with the activity backlog",
                    first.startswith(b"event: backlog") and b"hello from the test" in first, first[:60])

        # drawings, keep notes and the keep check across revisions
        drawn = notes.add(edit, "move it here", 15, 15, None, "picture",
                          drawing=[{"tool": "pen", "points": [[0.2, 0.2], [0.4, 0.3], [0.5, 0.5]]},
                                   {"tool": "arrow", "points": [[0.6, 0.6], [0.7, 0.65], [0.8, 0.8]]}])
        ok &= check("notes: a drawing is kept, gives the note its region, and is burnt into the still",
                    drawn["drawing"][1]["points"] == [[0.6, 0.6], [0.8, 0.8]] and drawn["region"][0] < 0.2
                    and drawn["crop"] and os.path.isfile(drawn["crop"]), drawn["region"])
        keep = notes.add(edit, "love the blue", 12, 18, None, keep=True)
        revisions.render_edit(E, edit, os.path.join(folder, "out", "v.mp4"), 1.0, None, True, "same")
        same = notes.keep_check(edit, keep)
        E2 = json.loads(open(edit).read())
        E2["shots"][1]["background"]["color"] = "#30c040"
        with open(edit, "w") as f:
            json.dump(E2, f)
        revisions.render_edit(spec.load(edit), edit, os.path.join(folder, "out", "v.mp4"), 1.0, None, True, "green")
        changed = notes.keep_check(edit, keep)
        md = notes.markdown(edit, [n for n in notes.load(edit) if n["status"] == "open"])
        ok &= check("notes: a keep note flags a later render that changed its range, and leads the agent view",
                    same["status"] == "kept" and changed["status"] == "changed" and "CHANGED" in md
                    and md.index("love the blue") < md.index("move it here")
                    and notes.open_changes(notes.load(edit)) and not any(notes.is_keep(n) for n in notes.open_changes(notes.load(edit))),
                    "%s / %s" % (same, changed))
        qa = notes.ask(edit, "Louder pop, or a different sound?")
        md1 = notes.markdown(edit, [])
        st5, _, ans = req("POST", "/api/asks/answer", {"edit": key, "id": qa["id"], "text": "different sound"},
                          {"Content-Type": "application/json", "X-Studio": "1"})
        md2 = notes.markdown(edit, [])
        ok &= check("notes: an agent's question waits for the person, and their answer reaches the agent view",
                    "not answered yet" in md1 and st5 == 200 and "answer: different sound" in md2, md2.splitlines()[3:5])
        from .. import resolve
        marks = resolve.review_markers(edit, notes.revisions(edit)[-1]["file"])
        ok &= check("resolve: open notes become timeline markers, red to change and green to keep",
                    sorted(set(m[1] for m in marks)) == ["Green", "Red"] and len(marks) == 3 and any(m[2] == "Keep #%d" % keep["id"] for m in marks),
                    marks)
        f1, _, _ = req("GET", "/fonts/SpaceGrotesk-Variable.ttf")
        f2, _, _ = req("GET", "/fonts/..%2Fstudio")
        plex = [req("GET", "/fonts/" + name) for name in
                ("IBMPlexSans-Regular.ttf", "IBMPlexSans-Medium.ttf", "IBMPlexMono-Regular.ttf")]
        s1, _, wav = req("GET", "/media/stem?%s&v=3&name=sfx" % q)
        s2, _, _ = req("GET", "/media/stem?%s&v=3&name=../mix" % q)
        k1, _, kj = req("GET", "/api/keep?%s&v=3" % q)
        ok &= check("review server: page fonts and per-stem audio are served, nothing else; keep checks per revision",
                    (f1, f2, s1, s2, k1) == (200, 404, 200, 404, 200) and wav[:4] == b"RIFF"
                    and all(status == 200 and data[:4] == b"\0\1\0\0" for status, _, data in plex)
                    and json.loads(kj)[str(keep["id"])]["status"] == "changed",
                    ((f1, f2, s1, s2, k1), [status for status, _, _ in plex]))
    finally:
        server.shutdown()
        server.server_close()
    return ok
