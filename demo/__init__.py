"""Countersign demo: a purchasing agent working through supplier messages under an approved budget.

Two modes, always labelled on screen and in every output:
  TEST DOUBLE  a scripted stand-in for the model (demo/fixture_model.py). The harness, ledger, sink and approval
               application are the real ones; only the "model" is a script. It is not Muse Spark and proves nothing
               about any model's behaviour. (`--mode fixture` is accepted as an old name for it.)
  LIVE         the Meta Model API (muse-spark-1.3) through the spend-capped client. Needs MODEL_API_KEY.
"""
