"""EcomClaw — the e-commerce layer on top of the OpenWorker harness.

Nothing here is imported by the upstream runtime unless it opts in: the package is
discovered lazily (see ``providers/capabilities.py``) and crashes are contained.
"""
