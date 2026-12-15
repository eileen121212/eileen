import os
import tempfile

os.environ.setdefault("HTSUM_HOME", tempfile.mkdtemp(prefix="htsum_test_"))
