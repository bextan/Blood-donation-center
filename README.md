# Crossmatch

Blood donation centre, built as a **service-based architecture**. Course project for Advanced Software Architecture.

| Read | What it is |
|---|---|
| `Project_Explained.pdf` | idea, pattern, pros and cons, bottlenecks and solutions |
| `Presentation.pdf` | the talk |
| [SRS.md](SRS.md) | what the system must do |
| [ADR.md](ADR.md) | eight architecture decisions |

## Run it

Python 3.12 or newer (developed on 3.14). Nothing to install.

```
python demo.py                          # starts everything and plays a story
                                        # donors :7080, staff :7090, hospitals :7095
python -m unittest discover -s tests    # 77 tests, about 10 seconds
python bench.py                         # five experiments, about 3 minutes
python tests/planted_faults.py          # plants 60 faults and checks that the tests notice, about 5 minutes
```

## Layout

```
crossmatch/public/     Appointments (public database)
crossmatch/clinical/   Donation, Laboratory, Stock, Orders (clinical database)
                       common.py: the unit, and the guard inside the database
crossmatch/gateway.py  API layer, started three times: donors, staff, hospitals
crossmatch/pages/      the three web pages
tests/                 behaviour, and the decisions of ADR.md as automatic checks
docs/                  sources of the two PDFs
```

**Not for clinical use.** Users are not signed in, traffic is not encrypted, and the medical rules are simplified.
