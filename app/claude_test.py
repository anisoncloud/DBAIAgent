
import os

from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

client = Anthropic(
    api_key=os.getenv("ANTHROPIC_API_KEY")
)

response = client.messages.create(
    model=os.getenv("CLAUDE_MODEL"),
    max_tokens=500,
    messages=[
        {
            "role": "user",
            "content": "Hello Claude! I am building an ERP AI Business Report Agent using Python and SQL Server. Introduce yourself."
        }
    ]
)

for block in response.content:
    if block.type == "text":
        print(block.text)
