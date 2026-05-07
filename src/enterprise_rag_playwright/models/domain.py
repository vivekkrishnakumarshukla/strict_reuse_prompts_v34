from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List


@dataclass(slots=True)
class CodeChunk:
    chunk_id: str
    file_path: str
    category: str
    symbol: str
    text: str
    start_line: int
    end_line: int
    token_count: int
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SearchHit:
    chunk: CodeChunk
    score: float

    def to_dict(self) -> Dict[str, Any]:
        return {"score": self.score, "chunk": self.chunk.to_dict()}


@dataclass(slots=True)
class LocatorCandidate:
    locator: str
    strategy: str
    score: float
    reason: str
    element_text: str = ""
    page_url: str = ""
    element_summary: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DOMElement:
    tag: str
    role: str
    text: str
    label: str
    placeholder: str
    input_type: str
    test_id: str
    element_id: str
    name: str
    css_path: str
    href: str
    value: str
    options: List[str]
    frame_path: str
    visible: bool
    url: str
    aria_label: str = ""
    title: str = ""
    xpath: str = ""
    accessible_name: str = ""
    direct_text: str = ""
    interactive: bool = False
    containerish: bool = False
    outer_html: str = ""
    js_path: str = ""
    preferred_css: str = ""
    preferred_xpath: str = ""
    css_match_count: int = 0
    xpath_match_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RouteSnapshot:
    url: str
    title: str
    discovered_links: List[str]
    elements: List[DOMElement]
    route_template: str = ""
    discovery_source: str = "direct"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "discovered_links": self.discovered_links,
            "elements": [e.to_dict() for e in self.elements],
            "route_template": self.route_template,
            "discovery_source": self.discovery_source,
        }


@dataclass(slots=True)
class StepAction:
    index: int
    raw_text: str
    action: str
    target: str = ""
    value: str = ""
    expected: str = ""
    page_hint: str = ""
    data_key: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class MethodCandidate:
    page_name: str
    method_name: str
    file_path: str
    score: float
    reason: str
    is_incomplete: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class GenerationDecision:
    step: StepAction
    decision_type: str
    page_name: str = ""
    method_name: str = ""
    locator_key: str = ""
    code_line: str = ""
    explanation: str = ""
    is_unmapped: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PageMethod:
    class_name: str
    method_name: str
    file_path: str
    body: str
    comments: List[str]
    parameters: List[str]
    line_start: int
    line_end: int
    is_incomplete: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class LocatorDefinition:
    key: str
    value: str
    file_path: str
    line_number: int
    comment: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class FrameworkManifest:
    framework_dir: str
    page_files: List[str] = field(default_factory=list)
    page_object_files: List[str] = field(default_factory=list)
    methods: List[PageMethod] = field(default_factory=list)
    locators: List[LocatorDefinition] = field(default_factory=list)
    tests_dir: str = ""
    fixtures_dir: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "framework_dir": self.framework_dir,
            "page_files": self.page_files,
            "page_object_files": self.page_object_files,
            "methods": [m.to_dict() for m in self.methods],
            "locators": [l.to_dict() for l in self.locators],
            "tests_dir": self.tests_dir,
            "fixtures_dir": self.fixtures_dir,
        }
