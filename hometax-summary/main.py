"""홈택스 합계표 일괄 저장 - 실행 파일."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from htsum.gui import main  # noqa: E402

if __name__ == "__main__":
    main()
