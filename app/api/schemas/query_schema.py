
from pydantic import BaseModel


class QuerySchema(BaseModel):

    query: str
    # 本轮之前的用户问题（最近几条），用于多轮追问继承上下文
    history: list[str] = []
