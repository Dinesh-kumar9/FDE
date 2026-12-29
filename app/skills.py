"""Spot the same skill written in different ways ("k8s" = "Kubernetes")."""
import re
from functools import lru_cache

# One skill per line: the name we show, then other ways people write it.
_SKILLS = """
Python | python3
Java
JavaScript | js | ecmascript
TypeScript | ts
C++ | cpp
C# | c sharp
.NET | dotnet | asp.net
Golang | go lang
Rust
PHP
Ruby | ruby on rails | rails
Kotlin
Swift
Scala
SQL
Bash | shell scripting | shell script
HTML | html5
CSS | css3
React | react.js | reactjs
React Native
Next.js | nextjs
Angular | angularjs
Vue | vue.js | vuejs
Tailwind | tailwind css
Node.js | nodejs | node
Express | express.js | expressjs
FastAPI | fast api
Django
Flask
Spring Boot | springboot | spring
GraphQL
REST APIs | rest api | restful | restful apis | rest | apis | api development | api integration
Microservices | microservice
PostgreSQL | postgres
MySQL
MongoDB | mongo
Redis
Elasticsearch | elastic search
Kafka | apache kafka
RabbitMQ
Celery
Docker
Kubernetes | k8s
Terraform
AWS | amazon web services
Azure | microsoft azure
GCP | google cloud | google cloud platform
CI/CD | ci cd | github actions | jenkins | gitlab ci
Git | github
Linux
Machine learning | ml | ml algorithms
Deep learning
NLP | natural language processing
Computer vision | opencv
Generative AI | genai | gen ai
LLMs | llm | large language models | large language model | gpt
LLM APIs | openai api | openai | gemini api | claude api | anthropic
Prompt engineering | prompting
RAG | retrieval augmented generation | retrieval-augmented generation
Embeddings | vector embeddings
Vector databases | vector database | vector db | pinecone | chroma | chromadb | faiss | weaviate | qdrant | pgvector | milvus
AI agents | ai agent | agentic ai | agentic | multi-agent | multi agent | agent orchestration
LangChain
LangGraph
LlamaIndex | llama index
CrewAI | crew ai
Google ADK | adk
MCP | model context protocol
LLM evaluation | evals | ragas | llm evals
Observability | langsmith | langfuse
Guardrails | ai security | ai safety
Fine-tuning | fine tuning | finetuning | lora | qlora
Hugging Face | huggingface | transformers
PyTorch
TensorFlow
Keras
scikit-learn | sklearn | scikit learn
pandas
NumPy
Statistics | statistical analysis | statistical modelling | statistical modeling
Data analysis | data analytics
Data visualisation | data visualization | matplotlib | seaborn
Power BI | powerbi
Tableau
Excel | ms excel | microsoft excel
Spark | apache spark | pyspark
Airflow | apache airflow
Databricks
Snowflake
dbt
Data pipelines | data pipeline | etl | elt
Big data | hadoop
MLOps | mlflow | model deployment | model serving
SageMaker | sage maker
Streamlit | gradio
n8n | zapier | make.com
Automation testing | selenium | playwright | cypress | test automation
Unit testing | pytest | junit | jest
System design | distributed systems
Data structures and algorithms | data structures | dsa | algorithms
Android
iOS
Flutter
Figma
UI/UX | ux design | ui design
Agile | scrum
Product management
Project management
Stakeholder management | customer communication | client communication | customer facing | customer-facing
Salesforce
SAP
Cybersecurity | cyber security | information security
"""

# Having the skill on the left means having the ones on the right.
_IMPLIES = {
    "PostgreSQL": ["SQL"], "MySQL": ["SQL"], "FastAPI": ["Python", "REST APIs"], "Django": ["Python"], "Flask": ["Python"],
    "React": ["JavaScript"], "Next.js": ["React", "JavaScript"], "Angular": ["JavaScript"], "Vue": ["JavaScript"],
    "TypeScript": ["JavaScript"], "Spring Boot": ["Java"], "Deep learning": ["Machine learning"],
    "PyTorch": ["Machine learning"], "TensorFlow": ["Machine learning"], "scikit-learn": ["Machine learning"],
    "LangChain": ["LLMs"], "LangGraph": ["LLMs", "AI agents"], "CrewAI": ["LLMs", "AI agents"], "RAG": ["LLMs"],
    "LLM APIs": ["LLMs"], "Prompt engineering": ["LLMs"],
}

# Ordinary words too: in running text these count only with a capital letter.
_ORDINARY_WORDS = {"express", "spring", "excel", "rest", "node", "swift", "rust", "flask", "rails", "spark", "scala",
                   "celery", "elastic search", "tableau", "snowflake", "playwright", "cypress", "chroma", "anthropic"}


@lru_cache
def _table() -> tuple[dict[str, str], re.Pattern]:
    names: dict[str, str] = {}
    for line in _SKILLS.strip().splitlines():
        forms = [form.strip() for form in line.split("|")]
        for form in forms:
            names[form.lower()] = forms[0]
    longest_first = sorted(names, key=len, reverse=True)  # "react native" before "react"
    # Not \b: skills such as C++, C# and .NET start or end with symbols.
    return names, re.compile(r"(?<![\w+#.])(" + "|".join(map(re.escape, longest_first)) + r")(?![\w+#])", re.I)


def find(text: str, prose: bool = True) -> list[str]:
    """Known skills mentioned in the text, in order, without repeats."""
    names, pattern = _table()
    words = (m.group(1) for m in pattern.finditer(text))
    return list(dict.fromkeys(names[w.lower()] for w in words
                              if not (prose and w.islower() and w in _ORDINARY_WORDS)))


def normalise(items: list[str]) -> list[str]:
    """Map a list of skills to our names. Unknown skills are kept as written."""
    out: list[str] = []
    for item in items:
        out.extend(find(item, prose=False) or [item.strip()])
    return list(dict.fromkeys(s for s in out if s))


def with_implied(names: list[str]) -> set[str]:
    """Add what a skill proves: someone who lists PostgreSQL shouldn't be told they lack SQL."""
    return {*names, *(implied for name in names for implied in _IMPLIES.get(name, []))}
