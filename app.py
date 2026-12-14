
import os
import re
import json
import pandas as pd
import streamlit as st
import plotly.express as px
import sqlglot

from dotenv import load_dotenv
from anthropic import Anthropic
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlglot import exp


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
DB_DRIVER = os.getenv(
    "DB_DRIVER",
    "ODBC Driver 17 for SQL Server"
)

if not ANTHROPIC_API_KEY or not CLAUDE_MODEL:
    st.error("Claude API configuration missing in .env")
    st.stop()

if not all([DB_SERVER, DB_NAME, DB_USER, DB_PASSWORD]):
    st.error("Database configuration missing in .env")
    st.stop()


# =========================================================
# 2. DATABASE CONNECTION
# =========================================================

connection_url = URL.create(
    "mssql+pyodbc",
    username=DB_USER,
    password=DB_PASSWORD,
    host=DB_SERVER,
    database=DB_NAME,
    query={
        "driver": DB_DRIVER,
        "TrustServerCertificate": "yes"
    }
)

engine = create_engine(
    connection_url,
    pool_pre_ping=True,
    connect_args={
        "timeout": 10
    }
)


# =========================================================
# 3. CLAUDE API CONNECTION
# =========================================================

client = Anthropic(
    api_key=ANTHROPIC_API_KEY
)


# =========================================================
# 4. DATABASE CONNECTION TEST
# =========================================================

import os
import urllib.parse

import streamlit as st

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError


def get_db_engine():

    try:
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USER")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv(
            "DB_DRIVER",
            "ODBC Driver 17 for SQL Server"
        )

        connection_string = (
            f"DRIVER={{{driver}}};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
            "Encrypt=yes;"
            "TrustServerCertificate=yes;"
        )

        encoded_connection = urllib.parse.quote_plus(
            connection_string
        )

        connection_url = URL.create(
                    "mssql+pyodbc",
                    username=DB_USER,
                    password=DB_PASSWORD,
                    host=DB_SERVER,
                    database=DB_NAME,
                    query={
                        "driver": DB_DRIVER,
                        "TrustServerCertificate": "yes"
                    }
                )

        engine = create_engine(
            connection_url,
            pool_pre_ping=True
        )

        # Connection test
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

        return engine

    except Exception as e:

        st.error(f"Database connection failed: {e}")

        raise


def test_database_connection():

    with engine.connect() as conn:

        result = conn.execute(
            text("SELECT DB_NAME() AS database_name")
        )

        return result.scalar()


# =========================================================
# 5. DATABASE SCHEMA READER
# =========================================================

@st.cache_data(ttl=300)

# def get_database_schema():    

#     query = """
#     SELECT
#         TABLE_SCHEMA,
#         TABLE_NAME,
#         COLUMN_NAME,
#         DATA_TYPE,
#         IS_NULLABLE
#     FROM INFORMATION_SCHEMA.COLUMNS
#     ORDER BY
#         TABLE_SCHEMA,
#         TABLE_NAME,
#         ORDINAL_POSITION
#     """

#     with engine.connect() as conn:

#         df = pd.read_sql_query(
#             query,
#             conn
#         )

#     schema = {}

#     for _, row in df.iterrows():

#         table_name = (
#             f"{row['TABLE_SCHEMA']}."
#             f"{row['TABLE_NAME']}"
#         )

#         if table_name not in schema:
#             schema[table_name] = []

#         schema[table_name].append({
#             "column": row["COLUMN_NAME"],
#             "type": row["DATA_TYPE"],
#             "nullable": row["IS_NULLABLE"]
#         })

#     return schema


# if not schema:
#         raise ValueError(
#             "Database schema is empty. "
#             "Please check database connection and permissions."
#         )

#     if "dbo.AspNetRoles" not in schema:
#         print("AspNetRoles table not found in schema.")

#     schema = get_database_schema()

#     raw_response = ask_claude_to_generate_sql(
#         question,
#         schema
#     )

def get_database_schema():

    engine = get_db_engine()

    schema_info = {}

    query = """
    SELECT
        TABLE_SCHEMA,
        TABLE_NAME,
        COLUMN_NAME,
        DATA_TYPE,
        IS_NULLABLE,
        ORDINAL_POSITION
    FROM INFORMATION_SCHEMA.COLUMNS
    ORDER BY
        TABLE_SCHEMA,
        TABLE_NAME,
        ORDINAL_POSITION;
    """

    with engine.connect() as connection:

        result = connection.execute(
            text(query)
        )

        rows = result.fetchall()

        for row in rows:

            table_name = f"{row.TABLE_SCHEMA}.{row.TABLE_NAME}"

            if table_name not in schema_info:
                schema_info[table_name] = []

            schema_info[table_name].append({

                "column": row.COLUMN_NAME,

                "data_type": row.DATA_TYPE,

                "nullable": row.IS_NULLABLE,

                "position": row.ORDINAL_POSITION

            })

    return schema_info

    



# =========================================================
# 6. GENERATE SQL USING CLAUDE
# =========================================================


def ask_claude_to_generate_sql(
    user_question,
    database_schema
):

    system_prompt = """
    You are an expert ERP Database Analyst.

    Convert business questions into SQL Server SELECT queries.

    Rules:
    1. Only generate SELECT queries.
    2. Never generate INSERT, UPDATE or DELETE.
    3. Use only supplied tables and columns.
    4. Use correct JOIN relationships.
    5. Use SQL Server T-SQL syntax.
    6. Never assume a column exists.
    7. Return valid JSON only.

    Response format:

    {
        "sql": "SELECT ...",
        "explanation": "Explanation"
    }
    """

    message = client.messages.create(
    model=CLAUDE_MODEL,
    max_tokens=2000,

    system=system_prompt,

    messages=[
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        "DATABASE SCHEMA:\n"
                        + json.dumps(
                            database_schema,
                            indent=2,
                            sort_keys=True
                        )
                    ),
                    "cache_control": {
                        "type": "ephemeral"
                    }
                },
                {
                    "type": "text",
                    "text": (
                        "USER QUESTION:\n"
                        + user_question
                    )
                }
            ]
        }
    ]
)

    # Extract TextBlock
    response_text = ""

    for block in message.content:
        if block.type == "text":
            response_text += block.text

    return response_text


# =========================================================
# 7. PARSE CLAUDE JSON RESPONSE
# =========================================================

def parse_claude_response(response):

    response = response.strip()

    # Remove Markdown code fences if present
    response = re.sub(
        r"^```(?:json)?\s*",
        "",
        response
    )

    response = re.sub(
        r"\s*```$",
        "",
        response
    )

    return json.loads(response)


# =========================================================
# 8. SQL VALIDATOR
# =========================================================

def validate_sql(sql, database_schema):

    try:

        sql = sql.strip()

        if not sql:
            return False, "Empty SQL query"

        # Only one statement is allowed
        statements = sqlglot.parse(
            sql,
            read="tsql"
        )

        if len(statements) != 1:
            return False, "Multiple SQL statements are not allowed"

        parsed = statements[0]

        if parsed is None:
            return False, "Invalid SQL query"

        # Only SELECT is allowed
        if not isinstance(parsed, exp.Select):
            return False, "Only SELECT queries are allowed"

        # Block SELECT INTO
        if parsed.find(exp.Into):
            return False, "SELECT INTO is not allowed"

        # Block restricted SQL operations
        blocked_keywords = [
            "OPENROWSET",
            "OPENDATASOURCE",
            "OPENQUERY",
            "XP_CMDSHELL"
        ]

        upper_sql = sql.upper()

        for keyword in blocked_keywords:

            if keyword in upper_sql:
                return False, f"Restricted operation: {keyword}"

        # Build allowed table list
        allowed_tables = {
            table.lower()
            for table in database_schema.keys()
        }

        # Validate every referenced table
        for table in parsed.find_all(exp.Table):

            table_name = table.name.lower()
            schema_name = (table.db or "dbo").lower()

            full_name = f"{schema_name}.{table_name}"

            if full_name not in allowed_tables:
                return False, (
                    f"Table not found in database schema: "
                    f"{full_name}"
                )

        # Limit maximum returned rows
        parsed = parsed.limit(200)

        safe_sql = parsed.sql(
            dialect="tsql"
        )

        return True, safe_sql

    except Exception as error:

        return False, str(error)


# =========================================================
# 9. EXECUTE SQL QUERY
# =========================================================

@st.cache_data(ttl=60, show_spinner=False)
def execute_sql_cached(sql, database_schema_json):

    database_schema = json.loads(
        database_schema_json
    )

    valid, result = validate_sql(
        sql,
        database_schema
    )

    if not valid:
        raise ValueError(result)

    with engine.connect() as conn:

        conn.execute(
            text("SET LOCK_TIMEOUT 5000")
        )

        df = pd.read_sql_query(
            text(result),
            conn
        )

    return df


# =========================================================
# 10. GENERATE BUSINESS REPORT
# =========================================================


def generate_business_report(
    question,
    sql,
    dataframe
):

    data = dataframe.head(30).to_json(
        orient="records",
        date_format="iso"
    )

    prompt = f"""
    You are a professional ERP Business Analyst.

    USER QUESTION:
    {question}

    EXECUTED SQL:
    {sql}

    QUERY RESULT:
    {data}

    Prepare a business report including:

    1. Executive Summary
    2. Important Findings
    3. Business Insights
    4. Recommendations
    5. Data Limitations

    Do not invent numbers.
    Use only supplied query results.
    """

    response = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=2500,
        messages=[
            {
                "role": "user",
                "content": prompt
            }
        ]
    )

    # Extract TextBlock from Claude response
    response_text = ""

    for block in response.content:

        if block.type == "text":
            response_text += block.text

    if not response_text:
        raise ValueError("Claude returned no report text")

    return response_text



# =========================================================
# 11. STREAMLIT USER INTERFACE
# =========================================================

st.set_page_config(
    page_title="ERP AI Business Assistant",
    page_icon="📊",
    layout="wide"
)

st.title("📊 ERP AI Business Assistant")

st.caption(
    "Ask questions about your ERP business data "
    "using natural language."
)


# =========================================================
# 12. SIDEBAR
# =========================================================

st.sidebar.title("ERP AI Settings")

try:

    database_name = test_database_connection()

    st.sidebar.success(
        f"Database Connected: {database_name}"
    )

    schema = get_database_schema()

    st.sidebar.metric(
        "Database Tables",
        len(schema)
    )


    import re

    def select_relevant_tables(question, schema, top_k=10):

        synonyms = {
            "company": ["companies", "organization", "account"],
            "companies": ["company", "organization", "account"],
            "customer": ["customers", "client", "crm"],
            "sales": ["sale", "invoice", "order", "revenue"],
            "purchase": ["purchases", "supplier", "vendor"],
            "supplier": ["suppliers", "vendor", "purchase"],
            "product": ["products", "item", "inventory"],
            "stock": ["inventory", "product", "warehouse"],
            "employee": ["employees", "staff", "hrm"],
            "attendance": ["employee", "attendance", "leave"],
            "accounting": ["accounts", "journal", "ledger"],
            "payment": ["payments", "receipt", "invoice"],
        }

        words = set(
            re.findall(r"[a-zA-Z0-9_]+", question.lower())
        )

        expanded_words = set(words)

        for word in words:
            expanded_words.update(
                synonyms.get(word, [])
            )

        scores = []

        for table_name, columns in schema.items():

            table_words = set(
                re.findall(
                    r"[a-zA-Z0-9_]+",
                    table_name.lower().replace(".", " ")
                )
            )

            column_words = set()

            for column in columns:
                column_words.update(
                    re.findall(
                        r"[a-zA-Z0-9_]+",
                        column["column"].lower()
                    )
                )

            table_score = len(
                expanded_words & table_words
            ) * 5

            column_score = len(
                expanded_words & column_words
            )

            total_score = table_score + column_score

            if total_score > 0:
                scores.append(
                    (table_name, total_score)
                )

        scores.sort(
            key=lambda item: item[1],
            reverse=True
        )

        selected_tables = [
            table_name
            for table_name, score in scores[:top_k]
        ]

        return {
            table: schema[table]
            for table in selected_tables
        }


    with st.sidebar.expander("View Database Tables"):

        for table_name in schema.keys():
            st.write(table_name)

except Exception as error:

    st.error(
        f"Database connection failed: {error}"
    )

    st.stop()


# =========================================================
# 13. CHAT INTERFACE
# =========================================================

if "messages" not in st.session_state:
    st.session_state.messages = []


# Display previous messages
for message in st.session_state.messages:

    with st.chat_message(message["role"]):

        st.markdown(message["content"])


# User question
question = st.chat_input(
    "Ask your ERP business question..."
)


if question:

    st.session_state.messages.append({
        "role": "user",
        "content": question
    })

    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):

        try:

            # STEP 1: Generate SQL
            with st.spinner("Claude is generating SQL..."):

                # Select relevant tables
                relevant_schema = select_relevant_tables(
                    question,
                    schema,
                    top_k=10
                )

                # Send only relevant schema to Claude
                raw_response = ask_claude_to_generate_sql(
                    question,
                    relevant_schema
                )

                response_json = parse_claude_response(
                    raw_response
                )

                sql = response_json.get("sql", "")

                explanation = response_json.get(
                    "explanation",
                    ""
                )

            if not sql:

                st.warning(explanation)

                st.session_state.messages.append({
                    "role": "assistant",
                    "content": explanation
                })

            else:

                # STEP 2: Validate and execute SQL
                with st.spinner("Executing SQL query..."):

                    df = execute_sql_cached(
                        sql,
                        json.dumps(relevant_schema, sort_keys=True)
                    )

                    safe_sql = validate_sql(
                        sql,
                        relevant_schema
                    )[1]

                # STEP 3: Generate report
                with st.spinner("Generating business report..."):

                    report = generate_business_report(
                        question,
                        safe_sql,
                        df
                    )

                # STEP 4: Display report
                st.subheader("Business Report")

                st.markdown(report)

                # STEP 5: Display data
                st.subheader("Database Results")

                st.caption(
                    f"Total Rows: {len(df)}"
                )

                st.dataframe(
                    df,
                    use_container_width=True
                )

                # STEP 6: Display SQL
                with st.expander("View Generated SQL"):

                    st.code(
                        safe_sql,
                        language="sql"
                    )

                # STEP 7: Generate chart
                numeric_columns = (
                    df.select_dtypes(
                        include="number"
                    ).columns.tolist()
                )

                if len(df.columns) >= 2 and numeric_columns:

                    st.subheader("Data Visualization")

                    x_column = st.selectbox(
                        "Select Category",
                        df.columns.tolist(),
                        key="chart_x"
                    )

                    y_column = st.selectbox(
                        "Select Numeric Value",
                        numeric_columns,
                        key="chart_y"
                    )

                    fig = px.bar(
                        df,
                        x=x_column,
                        y=y_column,
                        title="ERP Business Analysis"
                    )

                    st.plotly_chart(
                        fig,
                        use_container_width=True
                    )

                # Save assistant response
                assistant_response = (
                    report
                    + "\n\n### Database Results\n"
                    + f"Total Rows: {len(df)}"
                    + "\n\nSQL Query:\n```sql\n"
                    + safe_sql
                    + "\n```"
                )

                st.session_state.messages.append({
                    "role": "assistant",
                    "content": assistant_response
                })

        except Exception as error:

            error_message = str(error)

            st.error(
                f"Unable to generate report: {error_message}"
            )
        relevant_schema = select_relevant_tables(
            question,
            schema,
            top_k=10
        )

        raw_response = ask_claude_to_generate_sql(
            question,
            relevant_schema
        )

# =========================================================
# 14. CLEAR CHAT
# =========================================================

if st.sidebar.button("Clear Chat"):

    st.session_state.messages = []

    st.rerun()
#=============================================================
# 15. Relevent table select 
#=============================================================

import re

def select_relevant_tables(question, schema, top_k=10):

    # Business vocabulary and synonyms
    synonyms = {
        "company": ["companies", "organization", "account"],
        "companies": ["company", "organization", "account"],
        "customer": ["customers", "client", "crm"],
        "sales": ["sale", "invoice", "order", "revenue"],
        "purchase": ["purchases", "supplier", "vendor"],
        "supplier": ["suppliers", "vendor", "purchase"],
        "product": ["products", "item", "inventory"],
        "stock": ["inventory", "product", "warehouse"],
        "employee": ["employees", "staff", "hrm"],
        "attendance": ["employee", "attendance", "leave"],
        "accounting": ["accounts", "journal", "ledger"],
        "payment": ["payments", "receipt", "invoice"],
    }

    words = set(re.findall(r"[a-zA-Z0-9_]+", question.lower()))

    expanded_words = set(words)

    for word in words:
        expanded_words.update(synonyms.get(word, []))

    scores = []

    for table_name, columns in schema.items():

        table_words = set(
            re.findall(
                r"[a-zA-Z0-9_]+",
                table_name.lower().replace(".", " ")
            )
        )

        column_words = set()

        for column in columns:
            column_words.update(
                re.findall(
                    r"[a-zA-Z0-9_]+",
                    column["column"].lower()
                )
            )

        table_score = len(expanded_words & table_words) * 5
        column_score = len(expanded_words & column_words)

        total_score = table_score + column_score

        if total_score > 0:
            scores.append(
                (table_name, total_score)
            )

    scores.sort(
        key=lambda item: item[1],
        reverse=True
    )

    selected_tables = [
        table_name
        for table_name, score in scores[:top_k]
    ]

    return {
        table: schema[table]
        for table in selected_tables
    }

#===============================================
# Database Relationship
#=================================================

def get_database_relationships():
    engine = get_db_engine()
    relationships = {
        "primary_keys": {},
        "foreign_keys": []
    }

    # ---------------------------------
    # 1. Get Primary Keys
    # ---------------------------------

    pk_query = """
    SELECT
        s.name AS schema_name,
        t.name AS table_name,
        c.name AS column_name,
        ic.key_ordinal
    FROM sys.key_constraints kc

    INNER JOIN sys.tables t
        ON kc.parent_object_id = t.object_id

    INNER JOIN sys.schemas s
        ON t.schema_id = s.schema_id

    INNER JOIN sys.index_columns ic
        ON kc.parent_object_id = ic.object_id
        AND kc.unique_index_id = ic.index_id

    INNER JOIN sys.columns c
        ON ic.object_id = c.object_id
        AND ic.column_id = c.column_id

    WHERE kc.type = 'PK'

    ORDER BY
        s.name,
        t.name,
        ic.key_ordinal;
    """

    # ---------------------------------
    # 2. Get Foreign Keys
    # ---------------------------------

    fk_query = """
    SELECT
        ps.name AS parent_schema,
        pt.name AS parent_table,
        pc.name AS parent_column,

        rs.name AS referenced_schema,
        rt.name AS referenced_table,
        rc.name AS referenced_column,

        fk.name AS foreign_key_name

    FROM sys.foreign_keys fk

    INNER JOIN sys.foreign_key_columns fkc
        ON fk.object_id = fkc.constraint_object_id

    INNER JOIN sys.tables pt
        ON fkc.parent_object_id = pt.object_id

    INNER JOIN sys.schemas ps
        ON pt.schema_id = ps.schema_id

    INNER JOIN sys.columns pc
        ON fkc.parent_object_id = pc.object_id
        AND fkc.parent_column_id = pc.column_id

    INNER JOIN sys.tables rt
        ON fkc.referenced_object_id = rt.object_id

    INNER JOIN sys.schemas rs
        ON rt.schema_id = rs.schema_id

    INNER JOIN sys.columns rc
        ON fkc.referenced_object_id = rc.object_id
        AND fkc.referenced_column_id = rc.column_id

    ORDER BY
        pt.name,
        fk.name,
        fkc.constraint_column_id;
    """

    with engine.connect() as connection:

        # Read Primary Keys
        pk_result = connection.execute(text(pk_query))

        for row in pk_result.fetchall():

            table_name = (
                f"{row.schema_name}.{row.table_name}"
            )

            if table_name not in relationships["primary_keys"]:
                relationships["primary_keys"][table_name] = []

            relationships["primary_keys"][table_name].append(
                row.column_name
            )

        # Read Foreign Keys
        fk_result = connection.execute(text(fk_query))

        for row in fk_result.fetchall():

            relationships["foreign_keys"].append({

                "foreign_key_name": row.foreign_key_name,

                "from_table": (
                    f"{row.parent_schema}.{row.parent_table}"
                ),

                "from_column": row.parent_column,

                "to_table": (
                    f"{row.referenced_schema}.{row.referenced_table}"
                ),

                "to_column": row.referenced_column

            })

    return relationships



#============================================
#Schema Test
#============================================
schema = get_database_schema()

relationships = get_database_relationships()

st.subheader("Database Relationship Test")

st.write("Total Tables:", len(schema))

st.write(
    "Tables with Primary Keys:",
    len(relationships["primary_keys"])
)

st.write(
    "Total Primary Key Columns:",
    sum(
        len(columns)
        for columns in relationships["primary_keys"].values()
    )
)

st.write(
    "Total Foreign Key Relationships:",
    len(relationships["foreign_keys"])
)

st.subheader("Primary Keys")
st.json(relationships["primary_keys"])

st.subheader("Foreign Keys")
st.json(relationships["foreign_keys"])

#=============================================================================
#======Business Description Dictionary======================================
#==============================================
def get_business_descriptions():

    return {

        "AspNetUsers":
            "Stores registered system users and their account information.",

        "AspNetRoles":
            "Stores all roles created in the ERP system.",

        "AspNetUserRoles":
            "Maps users to their assigned roles.",

        "AspNetUserClaims":
            "Stores individual claims assigned to users.",

        "AspNetRoleClaims":
            "Stores permissions or claims assigned to roles.",

        "Employees":
            "Stores employee information and employment details.",

        "Customers":
            "Stores customer information.",

        "Suppliers":
            "Stores supplier information.",

        "SalesInvoices":
            "Stores sales invoices issued to customers.",

        "PurchaseOrders":
            "Stores purchase orders created for suppliers."

    }

    

#=========================================
# Business Knowledge Function
#============================================

def get_database_knowledge(schema, relationships):

    business_descriptions = {

        "AspNetUsers":
            "Stores registered system users.",

        "AspNetRoles":
            "Stores all roles created in the ERP system.",

        "AspNetUserRoles":
            "Maps users to their assigned roles.",

        "AspNetUserClaims":
            "Stores claims assigned to users.",

        "AspNetRoleClaims":
            "Stores permissions or claims assigned to roles.",

        "Employees":
            "Stores employee information and employment details.",

        "Customers":
            "Stores customer information.",

        "Suppliers":
            "Stores supplier information.",

        "SalesInvoices":
            "Stores sales invoices issued to customers.",

        "PurchaseOrders":
            "Stores purchase orders created for suppliers."
    }

    knowledge = {
        "tables": {},
        "relationships": relationships["foreign_keys"]
    }

    # Process all database tables
    for full_table_name, columns in schema.items():

        # Separate schema name and table name
        parts = full_table_name.split(".", 1)

        schema_name = parts[0]

        table_name = (
            parts[1] if len(parts) > 1 else parts[0]
        )

        # Build table knowledge
        knowledge["tables"][full_table_name] = {

            "schema_name": schema_name,

            "table_name": table_name,

            "description": business_descriptions.get(
                table_name,
                "Business description not yet defined."
            ),

            "columns": columns,

            "primary_keys": relationships[
                "primary_keys"
            ].get(full_table_name, [])

        }

    return knowledge

#===========================================
# Format database knowledge for Claude
#=============================================

def format_database_knowledge(knowledge):

    return json.dumps(
        knowledge,
        indent=2,
        ensure_ascii=False
    )
#===========================================
# knowledge Layer Test
#==========================================
schema = get_database_schema()

relationships = get_database_relationships()

knowledge = get_database_knowledge(
    schema,
    relationships
)

knowledge_text = format_database_knowledge(
    knowledge
)

st.subheader("Database Knowledge Layer Test")

st.write(
    "Total Tables:",
    len(knowledge["tables"])
)

st.write(
    "Total Relationships:",
    len(knowledge["relationships"])
)

st.write(
    "Knowledge Size:",
    len(knowledge_text),
    "characters"
)

# st.subheader("Role Table Knowledge")

# st.json(
#     knowledge["tables"].get(
#         "dbo.AspNetRoles",
#         "AspNetRoles not found"
#     )
# )
st.subheader("Role Table Discovery")

role_tables = {}

for full_table_name, table_info in knowledge["tables"].items():

    table_name = table_info["table_name"]

    if "role" in table_name.lower():

        role_tables[full_table_name] = table_info

if role_tables:

    for full_name, info in role_tables.items():

        st.write("Full Table Name:", full_name)

        st.write("Schema:", info["schema_name"])

        st.write("Table:", info["table_name"])

        st.write("Description:", info["description"])

        st.write("Primary Keys:", info["primary_keys"])

        st.dataframe(info["columns"])

else:

    st.warning("No Role-related tables found.")

st.subheader("User Role Relationships")

role_relationships = [
    relation
    for relation in knowledge["relationships"]
    if "AspNetRole" in relation["from_table"]
    or "AspNetRole" in relation["to_table"]
    or "AspNetUser" in relation["from_table"]
    or "AspNetUser" in relation["to_table"]
]

st.json(role_relationships)