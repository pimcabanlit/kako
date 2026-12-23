"""`kako break`: try to break Kako, then check what it promised (docs/architecture.md, "Trying to
break it").

Worker processes approve, refuse, retract and forge changes to one household at the same time while
they are killed with SIGKILL and their database connections are cut (`work.py`, `run.py`). Then
every promise is checked against what each worker wrote down as done before it died (`audit.py`). It
makes a database of its own, and drops it.
"""
