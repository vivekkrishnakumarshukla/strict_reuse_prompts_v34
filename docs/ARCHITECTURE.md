# Architecture Notes

## Core principle
The system is not "LLM writes everything from scratch".
It is:

1. index existing framework
2. retrieve reusable components
3. inspect live DOM
4. patch missing page object logic
5. generate test with strict step mapping

## Why separate `pages/` and `pageObjects/`
- `pages/` stores locators
- `pageObjects/` stores behaviors
- the generator can patch either layer independently

## Why the local vector store is simple
The included store is intentionally dependency-light for local execution.
For enterprise production, swap it with:
- pgvector
- Azure AI Search
- Elasticsearch
- Pinecone
