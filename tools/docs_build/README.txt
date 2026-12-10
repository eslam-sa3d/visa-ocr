The handover PDFs in docs/ are built from these scripts (reportlab; diagrams from dia/*.mmd with mmdc).

  python3 integration.py ../../docs/TrueZone-Integration-Guide.pdf dia 2.2.1
  python3 architecture.py ../../docs/TrueZone-Architecture-Document.pdf dia 2.2.1
  python3 api_reference.py ../../docs/TrueZone-API-Reference.pdf <captured API answers .json>
  python3 test_guide.py ../../docs/TrueZone-Test-Guide.pdf <test pack folder from tools/make_test_pack.py>
  python3 passport_testdata.py ../../docs/TrueZone-Passport-Test-Data.pdf <examples .json> <test pack folder>

Redraw a diagram after editing its .mmd: mmdc -i dia/sequence.mmd -o dia/sequence.png -w 1568 -b white
