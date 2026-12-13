
import os
import json

from anthropic import Anthropic
from dotenv import load_dotenv

from schema_reader import get_database_schema

load_dotenv()

client = Anthropic(
    api_key=os.getenv("ANTHROPIC_API_KEY")
)


def generate_sql(user_question):

    # Read ERP Database Schema
    schema = get_database_schema()

    prompt = f"""
You are an expert ERP Database Analyst
and Microsoft SQL Server Developer.

Your task is to generate SQL Server queries
based on the user's business questions.

DATABASE SCHEMA:

{json.dumps(schema, default=str)}

IMPORTANT RULES:

1. Generate only read-only SELECT queries.
2. Never generate INSERT, UPDATE or DELETE.
3. Never generate DROP, ALTER or CREATE.
4. Use only existing tables and columns.
5. Use correct JOIN relationships.
6. Follow SQL Server T-SQL syntax.
7. Never assume unknown business rules.
8. If information is missing, ask for clarification.
9. Use TOP 1000 for detail queries.
10. Return SQL only when the question is answerable.
11. Never access unrelated database objects.

USER QUESTION:

{user_question}
"""

    response = client.messages.create(
        model=os.getenv("CLAUDE_MODEL"),
        max_tokens=2000,
        messages=[
            {
                "role": "user",
                "content": prompt
            }
        ]
    )

    for block in response.content:
        if block.type == "text":
            return block.text.strip()

    return ""
