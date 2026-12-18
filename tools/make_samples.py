"""Creates six MADE-UP PCRF files. Every name, number and address here is invented."""
import sys
from pathlib import Path

import docx
import openpyxl
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, PageBreak

out = Path(sys.argv[1] if len(sys.argv) > 1 else "samples"); out.mkdir(exist_ok=True)


def word(name, parts):
    d = docx.Document()
    for h, body in parts:
        d.add_heading(h, 1)
        for p in body:
            d.add_paragraph(p)
    d.save(out / name)

word("PCRF_HLD.docx", [
    ("Overview", ["PCRF-MUM-01 is supplied by Oracle and is located in Mumbai.", "PCRF-DEL-01 is supplied by Oracle and is located in Delhi.",
                  "PCRF-MUM-01 connects to DRA-MUM-01 over the Gx interface."]),
    ("Redundancy", ["PCRF-MUM-01 uses an active-standby redundancy model.", "Each georedundant pair shares subscriber state between two sites. PCRF-MUM-01 and PCRF-MUM-02 form a georedundant pair."]),
    ("Features", ["PCRF-MUM-01 supports Usage Monitoring.", "PCRF-DEL-01 is planned to support Sponsored Data in a later phase."])])
word("PCRF_Upgrade_MOP.docx", [
    ("Purpose", ["This document describes the PCRF Release Upgrade procedure. PCRF Release Upgrade applies to PCRF-MUM-01."]),
    ("Steps", ["1. Take a backup of the policy database.", "2. Move traffic to the standby server.", "3. Upgrade the standby server and check the Gx peers.", "4. Switch over and upgrade the second server.",
               "Log in with user admin, password: Dem0Pass!9 before you start."]),
    ("Rollback", ["For PCRF Release Upgrade, the rollback time is 45 minutes.", "Confirm that the georedundant pair is in sync before you roll back."])])
s = getSampleStyleSheet()["Normal"]
SimpleDocTemplate(str(out / "PCRF_LLD.pdf")).build([Paragraph(t, s) for t in [
    "Low-level design. Mumbai PCRF A has management IP 192.0.2.14.", "Mumbai PCRF A is hosted at Navi Mumbai DC1."]] + [PageBreak()] +
    [Paragraph("PCRF-DEL-01 runs software version 15.1.", s)])
wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Nodes"
ws.append(["PCRF node inventory"]); ws.append([])
ws.append(["Node", "Type", "Vendor", "Circle", "OAM IP", "SW Version", "Rack"])
for r in [("PCRF-MUM-01", "PCRF", "Oracle", "MUM", "192.0.2.14", "15.0", "R12"), ("PCRF-MUM-02", "PCRF", "Oracle", "MUM", "192.0.2.15", "15.0", "R13"),
          ("PCRF-DEL-01", "PCRF", "Oracle", "DEL", "192.0.2.30", "15.0", "R02"), ("PCRF-CHN-01", "PCRF", "Oracle", "Chennai", "192.0.2.40", "15.0", "R07")]:
    ws.append(r)
wb.save(out / "Node_Inventory.xlsx")
wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Nov capacity"
ws.append(["Node name", "Licensed sessions", "Peak sessions", "Remarks"])
for r in [("PCRF-MUM-01", 2000000, 1500000, ""), ("PCRF-MUM-02", 2000000, 1300000, ""), ("PCRF-DEL-01", "15 lakh", "900,000", "Licence renewal due"), ("PCRF-CHN-01", 1000000, "NA", "Counter missing")]:
    ws.append(r)
wb.save(out / "Capacity_Report.xlsx")
(out / "PCRF_Golden_Config.yaml").write_text("""# made-up golden config
node:
  name: PCRF-MUM-01
  realm: epc.example.net
  oam_ip: 192.0.2.14
  admin:
    user: admin
    password: S3cretDemo!
snmp:
  community: demoCommunity1
features: [Usage Monitoring, Quota Management]
diameter_peers:
  - {host: DRA-MUM-01, ip: 192.0.2.51, interface: Gx, shared_secret: peerDemo77}
  - {host: PGW-MUM-01, ip: 192.0.2.61, interface: Gx, shared_secret: peerDemo78}
""")
print("\n".join(sorted(p.name for p in out.iterdir())))
