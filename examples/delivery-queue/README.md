# Delivery Queue: two wrong routes can agree

The long route and a shortcut both reuse a helper that fills a missing worker with a default. Parcels in the **ready** state normally have *no* assigned worker. If they acquire one during an upgrade, consumers looking for unreserved work will skip them. The schema and row count do not expose the problem.

Run from the repository root:

```sh
upgradebraid check examples/delivery-queue/parity-only.toml
upgradebraid check examples/delivery-queue/broken.toml
upgradebraid check examples/delivery-queue/fixed.toml
```

1. `parity-only.toml` passes **6/6**: identity and cross-route parity are necessary but insufficient.
2. `broken.toml` changes no migration or fixture; it adds a rule returning ready parcels with a worker. **8/10** checks pass; the other two each show the same two offending parcels on a different upgrade route (exit 1).
3. `fixed.toml` preserves unreserved rows. **10/10** pass, including the deliberately empty new installation (exit 0).

The reference route in the parity check is **also** checked against the independent rule. The empty fixture is not evidence that the rule can catch a bug: the broken, populated fixture is the positive control. Try `--samples 0` to hide witness values without changing counts or the exit status. Nothing in this example touches an on-disk application database.
