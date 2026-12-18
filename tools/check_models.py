"""Same check as the Test button in Settings, for all saved models:  python -m tools.check_models"""
from cgs import check, db, models

db.init()
good = True
for role in models.ROLES:
    m = models.get(role)
    r = check.run(m) if m else {"ok": False, "message": "Not set. Open Settings in the portal."}
    if not m and role in models.OPTIONAL:
        print(f"--    {role}: not set (optional)")
        continue
    good &= r["ok"]
    print(f"{'OK  ' if r['ok'] else 'FAIL'}  {role}: {r['message']}")
raise SystemExit(0 if good else 1)
