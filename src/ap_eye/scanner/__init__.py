"""Approved local GET adapter, ready for a separately configured HTTP tool.

``run`` owns one approved execution; ``http`` accepts only selectors for that run.
Target requests still use ``ap_eye.guard`` and verdicts stay in ``ap_eye.verdict``.
Worker registration and network isolation are separate integration work.
"""
