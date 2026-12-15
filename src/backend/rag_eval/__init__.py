"""Reproducible evaluation harness for Alcove hybrid (lexical + semantic) search.

See docs/RAG_EVAL.md. The harness ranks a small synthetic corpus with the
exact production ranking code (services.hybrid_search) and reports
recall@k / MRR for lexical-only, semantic-only and hybrid modes, so fusion
weights and embedding choices can be tuned with evidence (issue #56).
"""
