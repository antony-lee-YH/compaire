"""比較兩個 pickle 檔案的內容差異。

比較項目:
  1. 檔案層級:大小、位元組是否完全相同
  2. 內容層級:遞迴比對 dict / list / tuple / set / 物件屬性 / 純量,列出差異路徑

用法:
  uv run python src/compare_two_pickles.py a.pkl b.pkl [--float-tol 1e-9] [--max-diffs 50]

結束碼: 0 = 內容相同, 1 = 有差異, 2 = 無法讀取檔案。
注意:pickle.load 載入不受信任的檔案可執行任意程式碼,只比較你信任的檔案。
"""
import argparse
import math
import pickle
import sys
from dataclasses import dataclass, field


@dataclass
class Differ:
    float_tol: float = 0.0
    max_diffs: int = 50
    diffs: list = field(default_factory=list)
    total: int = 0
    _seen: set = field(default_factory=set)

    def add(self, path: str, msg: str) -> None:
        self.total += 1
        if len(self.diffs) < self.max_diffs:
            self.diffs.append(f"{path or '<root>'}: {msg}")

    def walk(self, a, b, path: str = "") -> None:
        if type(a) is not type(b):
            self.add(path, f"型別不同 {type(a).__name__} vs {type(b).__name__}")
            return

        # 防止循環參照造成無限遞迴
        pair = (id(a), id(b))
        if isinstance(a, (dict, list, tuple, set, frozenset)) or hasattr(a, "__dict__"):
            if pair in self._seen:
                return
            self._seen.add(pair)

        if isinstance(a, float):
            if not self._float_eq(a, b):
                self.add(path, f"{a!r} != {b!r}")
        elif isinstance(a, dict):
            for k in a.keys() - b.keys():
                self.add(f"{path}[{k!r}]", "只存在於 A")
            for k in b.keys() - a.keys():
                self.add(f"{path}[{k!r}]", "只存在於 B")
            for k in a.keys() & b.keys():
                self.walk(a[k], b[k], f"{path}[{k!r}]")
        elif isinstance(a, (list, tuple)):
            if len(a) != len(b):
                self.add(path, f"長度不同 {len(a)} vs {len(b)}")
            for i, (x, y) in enumerate(zip(a, b)):
                self.walk(x, y, f"{path}[{i}]")
        elif isinstance(a, (set, frozenset)):
            for x in a - b:
                self.add(path, f"只存在於 A: {x!r}")
            for x in b - a:
                self.add(path, f"只存在於 B: {x!r}")
        elif hasattr(a, "__dict__") and not isinstance(a, type):
            self.walk(vars(a), vars(b), path)
        else:
            self._leaf(a, b, path)

    def _float_eq(self, a: float, b: float) -> bool:
        if math.isnan(a) and math.isnan(b):  # NaN != NaN,但視為相同
            return True
        return a == b or (self.float_tol > 0 and abs(a - b) <= self.float_tol)

    def _leaf(self, a, b, path: str) -> None:
        try:
            equal = bool(a == b)
        except Exception:
            # 如 numpy array 的 == 會回傳陣列,bool() 會丟例外;退回比較 repr
            equal = repr(a) == repr(b)
        if not equal:
            self.add(path, f"{_short(a)} != {_short(b)}")


def _short(v, limit: int = 80) -> str:
    s = repr(v)
    return s if len(s) <= limit else s[: limit - 3] + "..."


def main() -> int:
    ap = argparse.ArgumentParser(description="比較兩個 pickle 檔案的內容")
    ap.add_argument("file_a")
    ap.add_argument("file_b")
    ap.add_argument("--float-tol", type=float, default=0.0, help="浮點數容許誤差(絕對值)")
    ap.add_argument("--max-diffs", type=int, default=50, help="最多列出幾筆差異")
    args = ap.parse_args()

    try:
        with open(args.file_a, "rb") as fa, open(args.file_b, "rb") as fb:
            raw_a, raw_b = fa.read(), fb.read()
        a, b = pickle.loads(raw_a), pickle.loads(raw_b)
    except Exception as e:
        print(f"[錯誤] 無法讀取: {type(e).__name__}: {e}")
        return 2

    print(f"A: {args.file_a}  ({len(raw_a)} bytes)")
    print(f"B: {args.file_b}  ({len(raw_b)} bytes)")
    print(f"位元組完全相同: {'是' if raw_a == raw_b else '否'}")

    d = Differ(float_tol=args.float_tol, max_diffs=args.max_diffs)
    d.walk(a, b)

    if d.total == 0:
        print("內容比對: 相同")
        return 0

    print(f"內容比對: 發現 {d.total} 處差異")
    for line in d.diffs:
        print(f"  - {line}")
    if d.total > len(d.diffs):
        print(f"  ... 另外 {d.total - len(d.diffs)} 處未列出(用 --max-diffs 調整)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
