"""
ERP AI Business Assistant
Natural language -> SQL (Claude) -> SQL Server -> Business report + data + chart
"""

import os
import re
import json

import pandas as pd
import plotly.express as px
import sqlglot
import streamlit as st

from anthropic import Anthropic
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlglot import exp


# =========================================================
# 0. PAGE CONFIG (must be the first Streamlit call)
# =========================================================

st.set_page_config(
    page_title="ERP AI Business Assistant",
    page_icon="📊",
    layout="wide",
)


# =========================================================
# 1. CONFIGURATION
# =========================================================

load_dotenv()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL")

DB_SERVER = os.getenv("DB_SERVER")
DB_NAME = os.getenv("DB_NAME")
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_DRIVER = os.getenv("DB_DRIVER", "ODBC Driver 17 for SQL Server")

MAX_ROWS = 200            # maximum rows returned to the user
REPORT_SAMPLE_ROWS = 30   # rows sent to Claude for the report

if not ANTHROPIC_API_KEY or not CLAUDE_MODEL:
    st.error("Claude API configuration missing in .env (ANTHROPIC_API_KEY, CLAUDE_MODEL)")
    st.stop()

if not all([DB_SERVER, DB_NAME, DB_USER, DB_PASSWORD]):
    st.error("Database configuration missing in .env (DB_SERVER, DB_NAME, DB_USER, DB_PASSWORD)")
    st.stop()


# =========================================================
# 2. CONNECTIONS (created once, reused on every rerun)
# =========================================================

@st.cache_resource
def get_engine():
    connection_url = URL.create(
        "mssql+pyodbc",
        username=DB_USER,
        password=DB_PASSWORD,
        host=DB_SERVER,
        database=DB_NAME,
        query={
            "driver": DB_DRIVER,
            "TrustServerCertificate": "yes",
        },
    )
    return create_engine(
        connection_url,
        pool_pre_ping=True,
        connect_args={"timeout": 10},
    )


@st.cache_resource
def get_claude_client():
    return Anthropic(api_key=ANTHROPIC_API_KEY)


engine = get_engine()
client = get_claude_client()


def test_database_connection():
    with engine.connect() as conn:
        return conn.execute(text("SELECT DB_NAME() AS database_name")).scalar()


# =========================================================
# 3. DATABASE SCHEMA + RELATIONSHIPS
# =========================================================

@st.cache_data(ttl=300, show_spinner=False)
def get_database_schema():
    query = """
    SELECT
        TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME,
        DATA_TYPE, IS_NULLABLE, ORDINAL_POSITION
    FROM INFORMATION_SCHEMA.COLUMNS
    ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION;
    """
    schema_info = {}
    with engine.connect() as conn:
        for row in conn.execute(text(query)).fetchall():
            table_name = f"{row.TABLE_SCHEMA}.{row.TABLE_NAME}"
            schema_info.setdefault(table_name, []).append({
                "column": row.COLUMN_NAME,
                "data_type": row.DATA_TYPE,
                "nullable": row.IS_NULLABLE,
                "position": row.ORDINAL_POSITION,
            })
    return schema_info


@st.cache_data(ttl=300, show_spinner=False)
def get_database_relationships():
    pk_query = """
    SELECT s.name AS schema_name, t.name AS table_name,
           c.name AS column_name, ic.key_ordinal
    FROM sys.key_constraints kc
    INNER JOIN sys.tables t   ON kc.parent_object_id = t.object_id
    INNER JOIN sys.schemas s  ON t.schema_id = s.schema_id
    INNER JOIN sys.index_columns ic
        ON kc.parent_object_id = ic.object_id
       AND kc.unique_index_id = ic.index_id
    INNER JOIN sys.columns c
        ON ic.object_id = c.object_id
       AND ic.column_id = c.column_id
    WHERE kc.type = 'PK'
    ORDER BY s.name, t.name, ic.key_ordinal;
    """

    fk_query = """
    SELECT
        ps.name AS parent_schema, pt.name AS parent_table, pc.name AS parent_column,
        rs.name AS referenced_schema, rt.name AS referenced_table, rc.name AS referenced_column,
        fk.name AS foreign_key_name
    FROM sys.foreign_keys fk
    INNER JOIN sys.foreign_key_columns fkc ON fk.object_id = fkc.constraint_object_id
    INNER JOIN sys.tables pt  ON fkc.parent_object_id = pt.object_id
    INNER JOIN sys.schemas ps ON pt.schema_id = ps.schema_id
    INNER JOIN sys.columns pc
        ON fkc.parent_object_id = pc.object_id
       AND fkc.parent_column_id = pc.column_id
    INNER JOIN sys.tables rt  ON fkc.referenced_object_id = rt.object_id
    INNER JOIN sys.schemas rs ON rt.schema_id = rs.schema_id
    INNER JOIN sys.columns rc
        ON fkc.referenced_object_id = rc.object_id
       AND fkc.referenced_column_id = rc.column_id
    ORDER BY pt.name, fk.name, fkc.constraint_column_id;
    """

    relationships = {"primary_keys": {}, "foreign_keys": []}

    with engine.connect() as conn:
        for row in conn.execute(text(pk_query)).fetchall():
            table_name = f"{row.schema_name}.{row.table_name}"
            relationships["primary_keys"].setdefault(table_name, []).append(row.column_name)

        for row in conn.execute(text(fk_query)).fetchall():
            relationships["foreign_keys"].append({
                "foreign_key_name": row.foreign_key_name,
                "from_table": f"{row.parent_schema}.{row.parent_table}",
                "from_column": row.parent_column,
                "to_table": f"{row.referenced_schema}.{row.referenced_table}",
                "to_column": row.referenced_column,
            })

    return relationships


# =========================================================
# 4. BUSINESS KNOWLEDGE LAYER
# =========================================================

# Key = table name WITHOUT schema (e.g. "Customers" for dbo.Customers)
BUSINESS_DESCRIPTIONS = {
    # Identity Module
    "Users": "Stores registered ERP system users, including their login and account information.",
    "Roles": "Stores all roles created in the ERP system.",
    "UserRoles": "Maps users to their assigned roles using UserId and RoleId.",
    "RoleClaims": "Stores claims and permissions associated with system roles.",
    "UserClaims": "Stores claims assigned to individual users.",
    "AspNetUsers": "Stores registered system users and their account information.",
    "AspNetRoles": "Stores all roles created in the ERP system.",
    "AspNetUserRoles": "Maps users to their assigned roles.",
    "AspNetUserClaims": "Stores individual claims assigned to users.",
    "AspNetRoleClaims": "Stores permissions or claims assigned to roles.",
    # HRM Module
    "Employees": "Stores employee information and employment details.",
    # CRM Module
    "Customers": "Stores customer information.",
    "Suppliers": "Stores supplier information.",
    # Sales Module
    "SalesInvoices": "Stores sales invoices issued to customers.",
    # Purchase Module
    "PurchaseOrders": "Stores purchase orders created for suppliers.",
}


@st.cache_data(ttl=300, show_spinner=False)
def get_database_knowledge():
    schema = get_database_schema()
    relationships = get_database_relationships()

    knowledge = {"tables": {}, "relationships": relationships["foreign_keys"]}

    for full_table_name, columns in schema.items():
        schema_name, _, table_name = full_table_name.partition(".")
        knowledge["tables"][full_table_name] = {
            "schema_name": schema_name,
            "table_name": table_name,
            "description": BUSINESS_DESCRIPTIONS.get(
                table_name, "Business description not yet defined."
            ),
            "columns": [
                {"column": c["column"], "data_type": c["data_type"], "nullable": c["nullable"]}
                for c in columns
            ],
            "primary_keys": relationships["primary_keys"].get(full_table_name, []),
        }

    return knowledge


# =========================================================
# 5. SMART TABLE SELECTION
# =========================================================

STOP_WORDS = {
    "show", "all", "the", "how", "many", "what", "is", "are", "of", "for",
    "me", "give", "list", "please", "total", "find", "get", "and", "with",
    "by", "in", "on", "to", "from", "which", "who", "a", "an", "this",
    "that", "last", "top", "each", "per", "do", "does", "have", "has",
}

SYNONYMS = {
    "vendor": ["supplier"], "vendors": ["supplier"],
    "supplier": ["supplier"], "suppliers": ["supplier"],
    "employee": ["employee", "staff"], "employees": ["employee", "staff"],
    "staff": ["employee"],
    "customer": ["customer", "client"], "customers": ["customer", "client"],
    "client": ["customer"], "clients": ["customer"],
    "purchase": ["purchase", "purchaseorder"], "purchases": ["purchase"],
    "sales": ["sale", "invoice", "order"], "sale": ["sale", "invoice"],
    "revenue": ["sale", "invoice", "amount"],
    "invoice": ["invoice"], "invoices": ["invoice"],
    "product": ["product", "item"], "products": ["product", "item"],
    "stock": ["inventory", "product", "warehouse"],
    "payment": ["payment", "receipt"], "payments": ["payment", "receipt"],
    "role": ["role", "permission"], "roles": ["role", "permission"],
    "user": ["user", "account"], "users": ["user", "account"],
    "company": ["company", "organization"], "companies": ["company", "organization"],
    "attendance": ["attendance", "leave", "employee"],
    "accounting": ["account", "journal", "ledger"],
}


def select_relevant_tables(question, knowledge, max_tables=8, max_total=15):
    words = set(re.findall(r"[a-zA-Z0-9_]+", question.lower())) - STOP_WORDS
    words = {w for w in words if len(w) >= 3}

    search_words = set(words)
    for word in words:
        search_words.update(SYNONYMS.get(word, []))
        if word.endswith("s") and len(word) > 3:
            search_words.add(word[:-1])   # crude singular: "orders" -> "order"

    table_scores = {}
    for full_table_name, info in knowledge["tables"].items():
        table_name = info["table_name"].lower()
        description = info["description"].lower()
        column_names = [c["column"].lower() for c in info["columns"]]

        score = 0
        for word in search_words:
            if word in table_name:
                score += 5
            if word in description:
                score += 2
            if any(word in col for col in column_names):
                score += 1

        if score > 0:
            table_scores[full_table_name] = score

    ranked = sorted(table_scores.items(), key=lambda item: item[1], reverse=True)
    selected = [name for name, _ in ranked[:max_tables]]
    core = set(selected)

    # Add directly related tables (FK neighbours) of the top tables, capped
    for rel in knowledge["relationships"]:
        if len(selected) >= max_total:
            break
        if rel["from_table"] in core and rel["to_table"] not in selected:
            selected.append(rel["to_table"])
        elif rel["to_table"] in core and rel["from_table"] not in selected:
            selected.append(rel["from_table"])

    selected = [t for t in selected if t in knowledge["tables"]]
    selected_set = set(selected)

    return {
        "tables": {name: knowledge["tables"][name] for name in selected},
        "relationships": [
            rel for rel in knowledge["relationships"]
            if rel["from_table"] in selected_set and rel["to_table"] in selected_set
        ],
    }


def compact_table_catalog(knowledge):
    """Fallback when keyword matching finds nothing (e.g. question in Bangla):
    send just table + column names so Claude can still pick the right tables."""
    return {
        "tables": {
            name: {
                "description": info["description"],
                "columns": [c["column"] for c in info["columns"]],
            }
            for name, info in knowledge["tables"].items()
        },
        "relationships": [
            f'{r["from_table"]}.{r["from_column"]} -> {r["to_table"]}.{r["to_column"]}'
            for r in knowledge["relationships"]
        ],
    }


# =========================================================
# 6. GENERATE SQL USING CLAUDE
# =========================================================

SQL_SYSTEM_PROMPT = """
You are an expert ERP Database Analyst for Microsoft SQL Server.

Convert business questions into a single SQL Server (T-SQL) SELECT query.

Rules:
1. Only generate one SELECT query (CTEs with WITH are allowed).
2. Never generate INSERT, UPDATE, DELETE, DROP, ALTER, EXEC, SELECT INTO or other write operations.
3. Use only the supplied tables and columns. Never assume a column exists.
4. Use the supplied foreign key relationships for JOINs.
5. Always use schema-qualified table names, e.g. dbo.Customers, wrapped in [] when needed.
6. Use TOP (n) instead of LIMIT. Give readable column aliases.
7. The user may write in English or Bangla; understand both.
8. If the supplied schema does not contain enough information,
   return an empty "sql" string and explain why in "explanation".
9. Return ONLY valid JSON, no markdown, in exactly this format:

{"sql": "SELECT ...", "explanation": "short explanation"}
"""


def ask_claude_to_generate_sql(user_question, selected_knowledge, history=None):
    schema_json = json.dumps(selected_knowledge, indent=1, ensure_ascii=False)

    history_text = ""
    if history:
        history_text = "PREVIOUS QUESTIONS AND SQL (for follow-up context):\n" + "\n".join(
            f"- Q: {h['question']}\n  SQL: {h['sql']}" for h in history
        ) + "\n\n"

    message = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=2000,
        system=SQL_SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": "DATABASE SCHEMA:\n" + schema_json,
                    "cache_control": {"type": "ephemeral"},
                },
                {
                    "type": "text",
                    "text": history_text + "USER QUESTION:\n" + user_question,
                },
            ],
        }],
    )

    return "".join(block.text for block in message.content if block.type == "text")


# =========================================================
# 7. PARSE CLAUDE JSON RESPONSE
# =========================================================

def parse_claude_response(response):
    response = response.strip()
    response = re.sub(r"^```(?:json)?\s*", "", response)
    response = re.sub(r"\s*```$", "", response)

    try:
        return json.loads(response)
    except json.JSONDecodeError:
        # Claude sometimes adds text around the JSON; take the outermost {...}
        match = re.search(r"\{.*\}", response, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise ValueError(f"Claude did not return valid JSON:\n{response[:500]}")


# =========================================================
# 8. SQL VALIDATOR
# =========================================================

BLOCKED_KEYWORDS = [
    "OPENROWSET", "OPENDATASOURCE", "OPENQUERY", "OPENXML",
    "XP_CMDSHELL", "SP_EXECUTESQL", "XP_", "SP_CONFIGURE",
]


def _cap_row_limit(parsed):
    """Cap returned rows at MAX_ROWS without raising an existing smaller TOP."""
    limit = parsed.args.get("limit")
    fetch = parsed.args.get("fetch") or (limit if isinstance(limit, exp.Fetch) else None)

    if isinstance(fetch, exp.Fetch):
        count = fetch.args.get("count")
        if isinstance(count, exp.Literal) and int(count.this) > MAX_ROWS:
            fetch.set("count", exp.Literal.number(MAX_ROWS))
        return parsed

    if parsed.args.get("offset") is not None:
        return parsed  # OFFSET without FETCH: leave it alone

    if isinstance(limit, exp.Limit):
        value = limit.expression
        if isinstance(value, exp.Literal) and not value.is_string and int(value.this) > MAX_ROWS:
            return parsed.limit(MAX_ROWS)
        return parsed  # already limited (TOP 10, TOP (@x) ...)

    return parsed.limit(MAX_ROWS)


def validate_sql(sql, allowed_tables):
    """allowed_tables: set of lower-case 'schema.table' names from the FULL schema."""
    try:
        sql = (sql or "").strip().rstrip(";")
        if not sql:
            return False, "Empty SQL query"

        upper_sql = sql.upper()
        for keyword in BLOCKED_KEYWORDS:
            if keyword in upper_sql:
                return False, f"Restricted operation: {keyword}"

        statements = [s for s in sqlglot.parse(sql, read="tsql") if s is not None]
        if len(statements) != 1:
            return False, "Exactly one SQL statement is allowed"

        parsed = statements[0]

        if not isinstance(parsed, exp.Select):
            return False, "Only SELECT queries are allowed"

        if parsed.args.get("into") is not None or parsed.find(exp.Into):
            return False, "SELECT INTO is not allowed"

        for node_type in (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Command):
            if parsed.find(node_type):
                return False, "Write / DDL operations are not allowed"

        cte_names = {cte.alias_or_name.lower() for cte in parsed.find_all(exp.CTE)}

        for table in parsed.find_all(exp.Table):
            table_name = table.name.lower()
            if not table_name:
                continue
            if not table.db and table_name in cte_names:
                continue
            if table.catalog and table.catalog.lower() != DB_NAME.lower():
                return False, f"Cross-database queries are not allowed: {table.sql(dialect='tsql')}"

            full_name = f"{(table.db or 'dbo').lower()}.{table_name}"
            if full_name not in allowed_tables:
                return False, f"Table not found in database schema: {full_name}"

        parsed = _cap_row_limit(parsed)
        return True, parsed.sql(dialect="tsql", pretty=True)

    except Exception as error:
        return False, f"SQL validation error: {error}"


# =========================================================
# 9. EXECUTE SQL QUERY (only already-validated SQL)
# =========================================================

@st.cache_data(ttl=60, show_spinner=False)
def run_query(safe_sql):
    with engine.connect() as conn:
        conn.execute(text("SET LOCK_TIMEOUT 5000"))
        conn.execute(text("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED"))
        df = pd.read_sql_query(text(safe_sql), conn)
        conn.rollback()  # never commit anything
    return df


# =========================================================
# 10. GENERATE BUSINESS REPORT
# =========================================================

def generate_business_report(question, sql, dataframe):
    data = dataframe.head(REPORT_SAMPLE_ROWS).to_json(
        orient="records", date_format="iso", force_ascii=False
    )

    prompt = f"""
You are a professional ERP Business Analyst.

USER QUESTION:
{question}

EXECUTED SQL:
{sql}

QUERY RESULT: {len(dataframe)} rows returned (max {MAX_ROWS}).
First {min(len(dataframe), REPORT_SAMPLE_ROWS)} rows:
{data}

Prepare a concise business report in Markdown with these sections:
1. Executive Summary
2. Important Findings
3. Business Insights
4. Recommendations
5. Data Limitations

Rules:
- Do not invent numbers. Use only the supplied query results.
- If the result is empty, say so clearly and suggest why.
- Write the report in the same language as the user question (English or Bangla).
"""

    response = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=2500,
        messages=[{"role": "user", "content": prompt}],
    )

    report = "".join(block.text for block in response.content if block.type == "text")
    if not report:
        raise ValueError("Claude returned no report text")
    return report


# =========================================================
# 11. FULL PIPELINE: question -> SQL -> data -> report
# =========================================================

def answer_question(question, knowledge, allowed_tables, history):
    relevant = select_relevant_tables(question, knowledge)
    if not relevant["tables"]:
        relevant = compact_table_catalog(knowledge)

    raw_response = ask_claude_to_generate_sql(question, relevant, history)
    response_json = parse_claude_response(raw_response)

    sql = (response_json.get("sql") or "").strip()
    explanation = response_json.get("explanation", "")

    if not sql:
        return {"type": "info", "content": explanation or "Could not generate SQL for this question."}

    valid, result = validate_sql(sql, allowed_tables)
    if not valid:
        return {
            "type": "error",
            "content": f"Generated SQL was rejected: {result}",
            "sql": sql,
        }

    safe_sql = result
    df = run_query(safe_sql)
    report = generate_business_report(question, safe_sql, df)

    return {
        "type": "report",
        "content": report,
        "sql": safe_sql,
        "explanation": explanation,
        "df": df,
        "question": question,
    }


# =========================================================
# 12. RENDER ONE ASSISTANT MESSAGE
# =========================================================

def render_assistant_message(msg, idx):
    msg_type = msg.get("type", "text")

    if msg_type == "info":
        st.warning(msg["content"])
        return

    if msg_type == "error":
        st.error(msg["content"])
        if msg.get("sql"):
            with st.expander("View Generated SQL"):
                st.code(msg["sql"], language="sql")
        return

    if msg_type != "report":
        st.markdown(msg["content"])
        return

    df = msg["df"]

    tab_report, tab_data, tab_chart, tab_sql = st.tabs(
        ["📝 Business Report", "📋 Data", "📈 Chart", "🧾 SQL"]
    )

    with tab_report:
        st.markdown(msg["content"])

    with tab_data:
        st.caption(f"Total Rows: {len(df)}" + (f" (limited to {MAX_ROWS})" if len(df) >= MAX_ROWS else ""))
        st.dataframe(df, use_container_width=True)
        st.download_button(
            "⬇️ Download CSV",
            df.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"erp_report_{idx}.csv",
            mime="text/csv",
            key=f"csv_{idx}",
        )

    with tab_chart:
        numeric_columns = df.select_dtypes(include="number").columns.tolist()
        if df.empty or len(df.columns) < 2 or not numeric_columns:
            st.info("Chart needs at least one category column and one numeric column.")
        else:
            non_numeric = [c for c in df.columns if c not in numeric_columns]
            x_options = non_numeric + numeric_columns
            c1, c2, c3 = st.columns(3)
            x_column = c1.selectbox("Category (X)", x_options, key=f"chart_x_{idx}")
            y_column = c2.selectbox("Value (Y)", numeric_columns, key=f"chart_y_{idx}")
            chart_type = c3.selectbox("Chart type", ["Bar", "Line", "Pie"], key=f"chart_t_{idx}")

            if chart_type == "Bar":
                fig = px.bar(df, x=x_column, y=y_column)
            elif chart_type == "Line":
                fig = px.line(df, x=x_column, y=y_column, markers=True)
            else:
                fig = px.pie(df, names=x_column, values=y_column)

            fig.update_layout(title="ERP Business Analysis")
            st.plotly_chart(fig, use_container_width=True, key=f"chart_{idx}")

    with tab_sql:
        if msg.get("explanation"):
            st.caption(msg["explanation"])
        st.code(msg["sql"], language="sql")


# =========================================================
# 13. HEADER + SIDEBAR
# =========================================================

st.title("📊 ERP AI Business Assistant")
st.caption("Ask questions about your ERP business data using natural language (English or Bangla).")

st.sidebar.title("ERP AI Settings")

try:
    database_name = test_database_connection()
    knowledge = get_database_knowledge()
except Exception as error:
    st.error(f"Database connection failed: {error}")
    st.stop()

allowed_tables = {name.lower() for name in knowledge["tables"].keys()}

st.sidebar.success(f"Database Connected: {database_name}")
c1, c2 = st.sidebar.columns(2)
c1.metric("Tables", len(knowledge["tables"]))
c2.metric("Relationships", len(knowledge["relationships"]))

with st.sidebar.expander("View Database Tables"):
    for table_name in knowledge["tables"].keys():
        st.write(table_name)

if st.sidebar.button("🔄 Reload Schema"):
    get_database_schema.clear()
    get_database_relationships.clear()
    get_database_knowledge.clear()
    st.rerun()

if st.sidebar.button("🗑️ Clear Chat"):
    st.session_state.messages = []
    st.rerun()

show_debug = st.sidebar.checkbox("Show debug tools", value=False)


# =========================================================
# 14. DEBUG TOOLS (optional, hidden by default)
# =========================================================

if show_debug:
    with st.expander("🔧 Debug: Table Selection", expanded=True):
        test_question = st.text_input(
            "Test question:", value="Show all suppliers", key="debug_question"
        )
        if st.button("Debug Table Selection"):
            selected = select_relevant_tables(test_question, knowledge)
            st.write("Selected Tables:", list(selected["tables"].keys()))
            st.write("Selected Relationships:", len(selected["relationships"]))
            st.json(selected, expanded=False)

        st.write(
            "Knowledge Size:",
            len(json.dumps(knowledge, ensure_ascii=False)),
            "characters",
        )


# =========================================================
# 15. CHAT INTERFACE
# =========================================================

if "messages" not in st.session_state:
    st.session_state.messages = []

# Show the whole conversation (charts stay interactive on every rerun)
for idx, message in enumerate(st.session_state.messages):
    with st.chat_message(message["role"]):
        if message["role"] == "user":
            st.markdown(message["content"])
        else:
            render_assistant_message(message, idx)

question = st.chat_input("Ask your ERP business question...")

if question:
    st.session_state.messages.append({"role": "user", "content": question})

    with st.chat_message("user"):
        st.markdown(question)

    # Last 3 successful queries give context for follow-up questions
    history = [
        {"question": m["question"], "sql": m["sql"]}
        for m in st.session_state.messages
        if m["role"] == "assistant" and m.get("type") == "report"
    ][-3:]

    with st.chat_message("assistant"):
        with st.spinner("Generating SQL, running query and preparing report..."):
            try:
                result = answer_question(question, knowledge, allowed_tables, history)
            except Exception as error:
                result = {"type": "error", "content": f"Unable to generate report: {error}"}

    st.session_state.messages.append({"role": "assistant", **result})
    st.rerun()