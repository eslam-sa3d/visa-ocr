The handover PDFs in docs/ are built from these scripts (reportlab; diagrams from dia/*.mmd with mmdc).

  python3 integration.py ../../docs/v<version>/TrueZone-Integration-Guide-v<version>.pdf dia <version>
  python3 architecture.py ../../docs/v<version>/TrueZone-Architecture-Document-v<version>.pdf dia <version>
  python3 api_reference.py ../../docs/v<version>/TrueZone-API-Reference-v<version>.pdf <captured API answers .json>
  python3 test_guide.py ../../docs/v<version>/TrueZone-Test-Guide-v<version>.pdf <test pack folder from tools/make_test_pack.py>
  python3 passport_testdata.py ../../docs/v<version>/TrueZone-Passport-Test-Data-v<version>.pdf <examples .json> <test pack folder>

Redraw a diagram after editing its .mmd: mmdc -i dia/sequence.mmd -o dia/sequence.png -w 1568 -b white

The PDF names carry the product version and sit in a folder per version (docs/v2.2.1/TrueZone-Integration-Guide-v2.2.1.pdf). tools/make_handover.sh takes the ones for the
version in VERSION and stops when one is missing, so build them into a new docs/v<version>/ folder for each version.
