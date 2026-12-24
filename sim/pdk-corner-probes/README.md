# pdk-corner-probes

Spec Appendix A deck A on the 45 joint `(MOS, R, C)` process corners of
spec Section 6.1 at 25 °C: the xhrpoly and uhrpoly resistance, both MIM
capacitances and the 1.8 V NMOS / PMOS drain-current magnitudes, one deck per
corner. It is the evidence the spec asks for before a composed corner may be
used: the include comparison with the pinned MOS template and the six probe
comparisons with the named references, plus the NC-21 control.

| Path | What it holds |
|---|---|
| `testbench/deck_a.spice` | The circuit body of deck A. The corner section, `.temp` and the control block come from `tb.json`, or from the `klt sim` request built from it. |
| `testbench/tb.json` | The manifest: `corners: ["joint"]`, 25 °C, one supply, the `op` and `ac` solves and the six measurements. Each expression names the plot it reads by ngspice's plot name (`op1.`, `ac1.`), because the harness runs both solves before evaluating any expression. |
| `records/<record-id>.{md,json}` | One append-only record per `probe-check`, never rewritten. The Markdown is the summary; the JSON holds every corner's ordered include list and every reading. |
| `corners/<record-id>/` | The record's bundle: the `klt sim` report, the PDK-relative form of the composed library, and per corner the kept deck (`<corner>.cir`) and engine log (`<corner>.log`). |

## Running it

The grid runs through `klt sim` on the batch fleet; a single corner may run
locally. From `sim/`:

```
python3 -m harness.cli klt-request pdk-corner-probes --timeout-s 60
<the klt sim command it prints>                                # --backend batch --wait-for-capacity 600
python3 -m harness.cli probe-check pdk-corner-probes <stage>/report.json
```

`klt-request` stages the request in `pdk-corner-probes/_klt/` (scratch,
git-ignored) with the composed library it names by absolute path; leave the
directory in place until `klt sim` has staged the files. `probe-check` holds
the report to the pinned PDK and to this repository's composed library,
judges the 21 composed corners and NC-21, and writes the record. A record is
written whatever the verdict — `pass`, `fail`, or `error` for an incomplete
or foreign report — and only a `pass` record exits 0.

`probe-check --corners <composed corner>` judges a subset: the report then
holds that corner, its named references and the NC-21 sections, and the
record says it is a partial selection, not the Section 6.1 campaign.
