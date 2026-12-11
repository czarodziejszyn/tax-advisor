import os

# Must run before app modules read settings (they are cached).
os.environ["EMBEDDING_MODEL"] = "fake"
os.environ["LANGFUSE_PUBLIC_KEY"] = ""
os.environ["LANGFUSE_SECRET_KEY"] = ""
os.environ["RERANK_MODEL"] = ""
os.environ["GUARD_MODEL"] = ""  # unit tests never call a real classifier
