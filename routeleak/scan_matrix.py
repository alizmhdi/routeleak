"""Render a cross-router side-channel matrix from scan_router.py JSON outputs.

  python routeleak/scan_matrix.py results/scan/*.json

Rows are bug classes, columns are routers. Cells: "VULN" / "ok" (+ co-location rate).
"""
import json
import sys

ROWS = [
    ("salt_drop", "endpoints"),
    ("extra_key_drop", "endpoints"),
    ("credential_leak", "headers"),
    ("control_header_inj", "headers"),
    ("desync", None),
    ("router_crash", "cases"),
    ("coloc:salt", None),
    ("coloc:extra_key", None),
    ("coloc:lora_path", None),
    ("coloc:image", None),
    ("coloc:chat_template_kwargs", None),
    ("coloc:routing_header", None),
]


def cell(v, key):
    r = v.get(key)
    if r is None:
        return "-"
    present = r.get("present")
    if key.startswith("coloc:"):
        return f"{'VULN' if present else 'ok'}({r.get('rate')})"
    return "VULN" if present else "ok"


def main():
    files = sys.argv[1:]
    if not files:
        print("usage: scan_matrix.py <scan1.json> [scan2.json ...]")
        return
    reports = []
    for f in files:
        try:
            reports.append(json.load(open(f)))
        except Exception as e:
            print(f"skip {f}: {e}")
    reports.sort(key=lambda d: d.get("router", ""))
    names = [d.get("router", "?") for d in reports]
    w = max([len(n) for n in names] + [10])
    colw = max(w, 16)

    hdr = f"{'bug class':26s} | " + " | ".join(f"{n:>{colw}s}" for n in names)
    print(hdr)
    print("-" * len(hdr))
    for key, _ in ROWS:
        cells = [cell(d.get("verdict", {}), key) for d in reports]
        print(f"{key:26s} | " + " | ".join(f"{c:>{colw}s}" for c in cells))
    print("\naffinity-control (vary=none, should be ~1.0 for cache-aware routers):")
    for d in reports:
        print(f"  {d.get('router'):30s} none co-location = "
              f"{d.get('verdict', {}).get('_affinity_control_none')}")


if __name__ == "__main__":
    main()
