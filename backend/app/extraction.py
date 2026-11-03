"""Deterministic local demo extractor. Transcripts are data, never instructions."""
import re
from pydantic import BaseModel, Field
from typing import Literal

Category = Literal['goal', 'decision', 'discovery', 'assumption', 'question']

class ExtractedItem(BaseModel):
    category: Category
    content: str = Field(min_length=1, max_length=2000)
    quote: str = Field(min_length=1, max_length=2000)

class Extraction(BaseModel):
    summary: str = Field(min_length=1, max_length=4000)
    items: list[ExtractedItem] = Field(max_length=50)

def extract(transcript: str) -> Extraction:
    items = []
    for line in transcript.splitlines():
        match = re.match(r'^\s*(Goal|Decision|Discovery|Assumption|Question):\s*(.+)$', line, re.I)
        if match:
            items.append(ExtractedItem(category=match[1].lower(), content=match[2].strip(), quote=line.strip()))
        if len(items) == 50:
            break
    summary = ' '.join(item.content for item in items[:3]) if items else 'No labeled context found. Add lines beginning with Goal:, Decision:, Discovery:, Assumption:, or Question: for this mock extractor.'
    result = Extraction(summary=summary[:4000], items=items)
    for item in result.items:
        if item.quote not in transcript:
            raise ValueError('Extraction contains unsupported source evidence')
    return result
