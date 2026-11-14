from pydantic import BaseModel, Field


class FeedbackSchema(BaseModel):

    query_id: int
    feedback: str = Field(pattern="^(up|down)$")
    reason: str | None = Field(default=None, max_length=500)
