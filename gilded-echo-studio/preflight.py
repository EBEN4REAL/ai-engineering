"""Production readiness entry point; see python preflight.py --help."""
from production.preflight import main

if __name__=='__main__':raise SystemExit(main())
