"""Restaurant AI agent CLI entrypoint.  Put GROQ_API_KEY in a .env file."""
import sys
from pathlib import Path

_BACKEND_DIR = str(Path(__file__).resolve().parent)
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from langgraph.types import Command  # noqa: E402

from dinemate.agent import (  # noqa: E402, F401
    DB,
    SYSTEM,
    Item,
    Parsed,
    State,
    app,
    get_llm,
    get_menu,
    init_db,
    reserve_all,
    reset_menu,
)

if __name__ == "__main__":
    init_db()
    config = {"configurable": {"thread_id": "table-1"}}
    result = app.invoke({}, config)
    while "__interrupt__" in result:
        print(result["__interrupt__"][0].value)
        result = app.invoke(Command(resume=input("> ")), config)
    print(result["reply"])
