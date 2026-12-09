def created(path: str, *rows: str) -> str:
    assert rows
    return f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(rows)} @@\n" + "".join(
        "+" + row + "\n" for row in rows
    )
