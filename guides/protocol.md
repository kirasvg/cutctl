# Guarded editing with OEP

Read a timeline's current revision before changing it. Use stable IDs for
targets and the registered operation for each edit. `studio check` validates
the document, and `studio schema --kind ops` describes accepted
operation forms. See the [OEP specification](../protocol/OEP.md) for the
versioned contract and the [quick start](agents-quickstart.md) for a worked
fixture.

```sh
./studio revision edit.json
./studio apply edit.json batch.json --dry-run
./studio apply edit.json batch.json
./studio check edit.json
```

Use the same base revision shown by `revision` in the batch. A stale revision
requires rereading the edit and rebuilding the intended operation. Dry runs
preview diagnostics before mutation. Use `studio undo --help` to restore the
latest guarded revision using the current edit digest.

## KEEP notes and what they block

A KEEP note protects the shots it covers, placed with the render the person marked. While
one is open, an operation batch goes through only if every change is a visual edit (`set`,
`text_edit`, `grade_edit`, keyframes, insert, remove or move of a layer or effect) on a shot
no open KEEP covers. Timing changes, audio changes, anything not tied to one shot, `undo`,
and every edit to a kept shot stay blocked, and the refusal names the note. A KEEP that
can't be placed (no shot anchor, or the render it was made on is gone) blocks everything.
