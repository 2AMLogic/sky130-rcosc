#!/usr/bin/env bash
#
# design/netlist.sh -- regenerate design/rcosc.spice from design/rcosc.sch.
#
#   design/rcosc.sch  --(xschem, through `klt netlist`)->  design/rcosc.spice
#
# The committed netlist is a build product of the committed schematic, never
# hand-edited.  Re-run after any change to design/rcosc.sch (or to
# design/gen_rcosc.py, which writes the schematic) and commit both together.
#
# Usage (from the repository root):
#   ./design/netlist.sh          # rewrite design/rcosc.spice in place
#   ./design/netlist.sh --check  # regenerate to a temp file and diff; non-zero
#                                # exit means the committed netlist is stale
#   ./design/netlist.sh <variant> [--check]
#                                # the same for a timing-resistor variant of
#                                # issue #74 (design/rcosc_<variant>.{sch,spice})
#
# `klt netlist` owns the xschem invocation: it forces the headless flags,
# bounds the run with a timeout and judges success by the netlist being
# freshly written rather than by xschem's exit status (3.4.7 exits 10 on a
# successful run).  The pinned PDK is resolved the same way sim/harness
# resolves it (sim/pdk.json search roots).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

args=()
VARIANT=""
for arg in "$@"; do
  if [[ "$arg" == "--check" ]]; then
    args+=("$arg")
  elif [[ -z "$VARIANT" && -n "$arg" ]]; then
    VARIANT="$arg"
  else
    echo "usage: $0 [<variant>] [--check]" >&2
    exit 2
  fi
done
if [[ -n "$VARIANT" ]]; then
  SCH="${REPO_ROOT}/design/rcosc_${VARIANT}.sch"
  OUT="${REPO_ROOT}/design/rcosc_${VARIANT}.spice"
else
  SCH="${REPO_ROOT}/design/rcosc.sch"
  OUT="${REPO_ROOT}/design/rcosc.spice"
fi

PDK_ROOT="${PDK_ROOT:-$HOME/.ciel}"
PDK="${PDK:-sky130A}"
RCFILE="${PDK_ROOT}/${PDK}/libs.tech/xschem/xschemrc"

# `klt netlist` writes the provenance header with the schematic's absolute
# path; strip only that one comment line so the committed file does not
# depend on where the tree is checked out.
STAMP="$(mktemp -d)"
trap 'rm -rf "${STAMP}"' EXIT

if [[ "${args[*]:-}" == *--check* ]]; then
  klt netlist "${SCH}" -o "${STAMP}/rcosc.spice" --backend local \
    --rcfile "${RCFILE}" --pdk "${PDK}" --pdk-root "${PDK_ROOT}" >/dev/null
  grep -v '^\*\* sch_path:' "${STAMP}/rcosc.spice" > "${STAMP}/norm.spice"
  if diff -u "${OUT}" "${STAMP}/norm.spice" >/dev/null; then
    echo "netlist.sh --check: ${OUT#"${REPO_ROOT}/"} is up to date with ${SCH#"${REPO_ROOT}/"}"
    exit 0
  fi
  echo "netlist.sh --check: STALE -- re-run ./design/netlist.sh ${VARIANT}" >&2
  diff -u "${OUT}" "${STAMP}/norm.spice" | head -40 >&2 || true
  exit 1
fi

klt netlist "${SCH}" -o "${STAMP}/rcosc.spice" --backend local \
  --rcfile "${RCFILE}" --pdk "${PDK}" --pdk-root "${PDK_ROOT}" >/dev/null
grep -v '^\*\* sch_path:' "${STAMP}/rcosc.spice" > "${OUT}"
echo "netlist.sh: wrote ${OUT#"${REPO_ROOT}/"} from ${SCH#"${REPO_ROOT}/"} ($(grep -c '^[XV]' "${OUT}") element lines)"
