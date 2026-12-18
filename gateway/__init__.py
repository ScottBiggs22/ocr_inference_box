"""Authenticating gateway for the OCR service (runs on the rented GPU box, loopback only).

Modelled on bkn301-qvac-inference/gateway; see docs/SECURITY.md for what was copied and which of
that repo's recorded gaps are closed here (mandatory pepper, streaming size cap, failed-auth audit,
image validation, no docs routes). It never logs, stores or echoes page content.
"""
