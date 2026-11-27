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
