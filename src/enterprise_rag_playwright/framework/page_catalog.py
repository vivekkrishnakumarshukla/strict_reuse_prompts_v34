from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlparse

from enterprise_rag_playwright.models.domain import FrameworkManifest, RouteSnapshot
from enterprise_rag_playwright.framework.language import preferred_extension

STOPWORDS = {"app", "apps", "ui", "web", "page", "pages", "screen", "view", "index", "default", "main"}
_DYNAMIC_SEGMENT = re.compile(r'(^|/):id(?=/|$)')


def to_pascal(text: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9]+", text)
    if not tokens:
        return "Home"
    return "".join(token[:1].upper() + token[1:] for token in tokens)


def _split_tokens(value: str) -> set[str]:
    expanded = re.sub(r"([a-z0-9])([A-Z])", r" ", value or "")
    return {
        token.lower()
        for token in re.findall(r"[A-Za-z0-9]+", expanded)
        if len(token) > 2 and token.lower() not in STOPWORDS
    }


def existing_page_classes(manifest: FrameworkManifest) -> list[str]:
    classes: set[str] = set()
    for page_file in manifest.page_files:
        classes.add(Path(page_file).stem)
    for page_object_file in manifest.page_object_files:
        classes.add(Path(page_object_file).stem)
    return sorted(classes)


def preferred_source_extension(framework_dir: Path, manifest: FrameworkManifest | None = None) -> str:
    return preferred_extension(framework_dir, manifest)


def _existing_class_match(manifest: FrameworkManifest | None, haystack: str) -> str | None:
    if not manifest:
        return None
    haystack_tokens = _split_tokens(haystack)
    best_score = 0
    best_class = None
    for class_name in existing_page_classes(manifest):
        class_tokens = _split_tokens(class_name.replace("Page", "")) | {class_name.lower()}
        score = len(class_tokens & haystack_tokens)
        lowered = class_name.lower()
        if lowered in haystack:
            score += 3
        base = lowered.replace("page", "")
        if base and base in haystack:
            score += 2
        if score > best_score:
            best_score = score
            best_class = class_name
    return best_class if best_score > 0 else None


def _route_hint(snapshot: RouteSnapshot) -> str:
    template = snapshot.route_template or snapshot.url
    low = f"{snapshot.url} {template} {snapshot.title}".lower()
    if any(token in low for token in ["login", "sign in", "signin", "authentication", "auth"]):
        return "LoginPage"
    if any(token in low for token in ["inventory", "products", "catalog", "dashboard", "home"]):
        return "DashboardPage"
    if any(token in low for token in ["submission", "submissions", "/new"]):
        return "NewSubmissionWizardPage"
    if any(token in low for token in ["review", ":id"]):
        return "SubmissionReviewPage"
    if any(token in low for token in ["cart", "basket"]):
        return "CartPage"
    if any(token in low for token in ["checkout"]):
        return "CheckoutPage"
    return ""


def infer_page_class_name(snapshot: RouteSnapshot, manifest: FrameworkManifest | None = None, existing_only: bool = False) -> str:
    haystack = f"{snapshot.url} {snapshot.route_template} {snapshot.title}".lower()
    matched = _existing_class_match(manifest, haystack)
    if matched:
        return matched
    guessed = _route_hint(snapshot)
    if guessed:
        return guessed
    if existing_only:
        return ""
    parsed = urlparse(snapshot.route_template or snapshot.url)
    parts = [part for part in parsed.path.split('/') if part and part.lower() not in STOPWORDS and part != ':id']
    source = parts[-1] if parts else (snapshot.title or parsed.netloc or "Home")
    return f"{to_pascal(source)}Page"


def group_snapshots_by_page_class(
    snapshots: list[RouteSnapshot],
    manifest: FrameworkManifest | None = None,
    existing_only: bool = False,
) -> dict[str, list[RouteSnapshot]]:
    grouped: dict[str, list[RouteSnapshot]] = {}
    for snapshot in snapshots:
        class_name = infer_page_class_name(snapshot, manifest=manifest, existing_only=existing_only)
        if not class_name:
            continue
        grouped.setdefault(class_name, []).append(snapshot)
    return grouped


def page_file_for_class(framework_dir: Path, manifest: FrameworkManifest, class_name: str) -> Path:
    target_base = class_name.lower().replace("page", "")
    for page_file in manifest.page_files:
        stem = Path(page_file).stem.lower().replace("page", "")
        if stem == target_base or class_name.lower() == Path(page_file).stem.lower() or target_base in stem:
            return Path(page_file)
    return framework_dir / "pages" / f"{class_name}{preferred_source_extension(framework_dir, manifest)}"


def page_object_file_for_class(framework_dir: Path, manifest: FrameworkManifest, class_name: str) -> Path:
    target_base = class_name.lower().replace("page", "")
    for locator_file in manifest.page_object_files:
        stem = Path(locator_file).stem.lower().replace("page", "")
        if stem == target_base or class_name.lower() == Path(locator_file).stem.lower() or target_base in stem:
            return Path(locator_file)
    return framework_dir / "pageObjects" / f"{class_name}{preferred_source_extension(framework_dir, manifest)}"
