"""What the reads tests count in a logged plan (explain_helpers.scans_of, rows_read)."""

from typing import Any

from explain_helpers import Scan, rows_read, scans_of


def _node(kind: str, rows: int, loops: int = 1, hit: int = 0, **more: Any) -> dict[str, Any]:
    more = {k.replace("_", " "): v for k, v in more.items()}
    return {
        "Node Type": kind,
        "Actual Rows": rows,
        "Actual Loops": loops,
        "Shared Hit Blocks": hit,
        **more,
    }


PLAN = {
    "Plan": _node(
        "Nested Loop", 3, hit=100,
        Plans=[
            # a bitmap of two indexes: 40 + 25 entries, 12 rows of the heap, 2 of them filtered out
            _node(
                "Bitmap Heap Scan", 10, hit=30, Relation_Name="a", Rows_Removed_by_Filter=2,
                Plans=[_node("BitmapAnd", 0, hit=9, Plans=[
                    _node("Bitmap Index Scan", 40, hit=5, Index_Name="a_x"),
                    _node("Bitmap Index Scan", 25, hit=4, Index_Name="a_y"),
                ])],
            ),
            # read whole, with a probe of an index per row in its filter
            _node(
                "Seq Scan", 1, hit=50, Relation_Name="b", Rows_Removed_by_Filter=19,
                Plans=[_node("Index Scan", 1, 20, hit=44, Relation_Name="c", Index_Name="c_pkey")],
            ),
            _node("Index Only Scan", 7, 2, hit=6, Relation_Name="c", Index_Name="c_z",
                  Heap_Fetches=3),
            _node("Index Only Scan", 0, 5, Relation_Name="c", Index_Name="c_z", Heap_Fetches=10),
            _node("Index Scan", 0, 0, Relation_Name="a", Index_Name="a_x"),
        ],
    )
}  # fmt: skip


def test_each_scan_is_counted_once_with_its_own_pages() -> None:
    assert list(scans_of(PLAN)) == [
        Scan("Bitmap Heap Scan", "a", None, 1, 0, 12, 30),
        Scan("Bitmap Index Scan", "a", "a_x", 1, 40, 0, 0),
        Scan("Bitmap Index Scan", "a", "a_y", 1, 25, 0, 0),
        Scan("Seq Scan", "b", None, 1, 20, 20, 6),
        Scan("Index Scan", "c", "c_pkey", 20, 20, 20, 44),
        Scan("Index Only Scan", "c", "c_z", 2, 14, 3, 6),
        Scan("Index Only Scan", "c", "c_z", 5, 0, 0, 0),
        Scan("Index Scan", "a", "a_x", 0, 0, 0, 0),
    ]


def test_the_rows_read_are_what_the_scans_returned_or_threw_away() -> None:
    assert rows_read([PLAN, PLAN], ("public.a", "public.b", "private.c", "public.d")) == {
        "a": 130,
        "b": 40,
        "c": 68,
    }
