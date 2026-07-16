"""Offline evaluation harness for the live voice agent.

Runs scripted caller scenarios against `voice.agent.respond` in-process (no telephony,
no Celery), scores every reply with a deterministic layer + a skeptical LLM judge, and
reports per prompt-version so the sales-response framework can be measured and regressions
caught. See `voice/eval/README` docstrings and `manage.py eval_agent`.
"""
