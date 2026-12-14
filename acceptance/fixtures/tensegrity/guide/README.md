# Guide-agent inputs for the acceptance scenarios (synthetic)

Copies of the data files in `tests/fixtures/tensegrity/guide/` (`dhrithi/`, `lab/`, `samya/`, `traces/`, `wire/`),
byte for byte. Every file is **synthetic**: nothing here was observed from a real runtime. Sources, licences and how
the derived files are regenerated are in `tests/fixtures/tensegrity/guide/README.md`.

`tests/unit/test_acceptance_tensegrity_fixtures.py` fails when a copy here differs from its source, so regenerate
there and copy again:

```sh
for d in dhrithi lab samya traces wire; do
  rm -rf acceptance/fixtures/tensegrity/guide/$d
  cp -R tests/fixtures/tensegrity/guide/$d acceptance/fixtures/tensegrity/guide/
done
```
