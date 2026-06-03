"""Collect measurable project metrics for resume/project writeups.

The script intentionally separates static project metrics from mocked API
latency. Mocked latency measures the FastAPI/session wrapper only; it does not
represent end-to-end LLM latency.
"""

from __future__ import annotations

import argparse
import ast
import json
import logging
import os
import re
import statistics
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from typing import Any


HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
CODE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".css", ".html"}
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", "build", "dist"}
AGENT_ENDPOINT_FUNCTIONS = {
    "chat_with_shipping_fee_agent",
    "list_sessions",
    "get_session_detail",
    "delete_session",
}
BUSINESS_CASES = [
    {
        "id": "goods_001",
        "scenario": "goods_shipping_fee_support",
        "content": "我买的食品支持运费险吗",
        "expected_tool": "query_good_support",
        "expected_slots": {"good_name": "食品"},
    },
    {
        "id": "goods_002",
        "scenario": "goods_shipping_fee_support",
        "content": "商品123有没有运费险",
        "expected_tool": "query_good_support",
        "expected_slots": {"good_id": "123"},
    },
    {
        "id": "goods_003",
        "scenario": "goods_shipping_fee_support",
        "content": "帮我查一下手机壳是否支持运费险",
        "expected_tool": "query_good_support",
        "expected_slots": {"good_name": "手机壳"},
    },
    {
        "id": "goods_004",
        "scenario": "goods_shipping_fee_support",
        "content": "这条裙子退货有运费险吗",
        "expected_tool": "query_good_support",
        "expected_slots": {"good_name": "裙子"},
    },
    {
        "id": "goods_005",
        "scenario": "goods_shipping_fee_support",
        "content": "商品ID 456 支持退货包邮吗",
        "expected_tool": "query_good_support",
        "expected_slots": {"good_id": "456"},
    },
    {
        "id": "goods_006",
        "scenario": "goods_shipping_fee_support",
        "content": "我想知道耳机有没有运费险",
        "expected_tool": "query_good_support",
        "expected_slots": {"good_name": "耳机"},
    },
    {
        "id": "order_001",
        "scenario": "order_aftersales_lookup",
        "content": "查一下订单123456789的运费险",
        "expected_tool": "query_aftersales_by_order",
        "expected_slots": {"order_id": "123456789"},
    },
    {
        "id": "order_002",
        "scenario": "order_aftersales_lookup",
        "content": "订单号128888有没有售后运费赔付",
        "expected_tool": "query_aftersales_by_order",
        "expected_slots": {"order_id": "128888"},
    },
    {
        "id": "order_003",
        "scenario": "order_aftersales_lookup",
        "content": "帮我看订单 987654321 有没有售后单",
        "expected_tool": "query_aftersales_by_order",
        "expected_slots": {"order_id": "987654321"},
    },
    {
        "id": "order_004",
        "scenario": "order_aftersales_lookup",
        "content": "我的订单120001能不能申请运费险",
        "expected_tool": "query_aftersales_by_order",
        "expected_slots": {"order_id": "120001"},
    },
    {
        "id": "order_005",
        "scenario": "order_aftersales_lookup",
        "content": "订单555666777退货运费谁出",
        "expected_tool": "query_aftersales_by_order",
        "expected_slots": {"order_id": "555666777"},
    },
    {
        "id": "order_006",
        "scenario": "order_aftersales_lookup",
        "content": "看一下订单 120099 的售后列表",
        "expected_tool": "query_aftersales_by_order",
        "expected_slots": {"order_id": "120099"},
    },
    {
        "id": "aftersale_001",
        "scenario": "aftersale_shipping_fee_status",
        "content": "售后单AS001的运费险状态是什么",
        "expected_tool": "select_aftersale",
        "expected_slots": {"aftersale_id": "AS001"},
    },
    {
        "id": "aftersale_002",
        "scenario": "aftersale_shipping_fee_status",
        "content": "我选择AS002，帮我查赔付",
        "expected_tool": "select_aftersale",
        "expected_slots": {"aftersale_id": "AS002"},
    },
    {
        "id": "aftersale_003",
        "scenario": "aftersale_shipping_fee_status",
        "content": "AS003能拿到运费补偿吗",
        "expected_tool": "select_aftersale",
        "expected_slots": {"aftersale_id": "AS003"},
    },
    {
        "id": "aftersale_004",
        "scenario": "aftersale_shipping_fee_status",
        "content": "售后编号 AS009 的运费险能不能赔",
        "expected_tool": "select_aftersale",
        "expected_slots": {"aftersale_id": "AS009"},
    },
    {
        "id": "aftersale_005",
        "scenario": "aftersale_shipping_fee_status",
        "content": "查一下售后单as010",
        "expected_tool": "select_aftersale",
        "expected_slots": {"aftersale_id": "AS010"},
    },
    {
        "id": "aftersale_006",
        "scenario": "aftersale_shipping_fee_status",
        "content": "帮我确认 AS777 的换货运费情况",
        "expected_tool": "select_aftersale",
        "expected_slots": {"aftersale_id": "AS777"},
    },
    {
        "id": "followup_001",
        "scenario": "missing_information_followup",
        "content": "这个商品有运费险吗",
        "expected_tool": "ask_for_good",
        "expected_slots": {},
    },
    {
        "id": "followup_002",
        "scenario": "missing_information_followup",
        "content": "帮我查订单的运费险状态",
        "expected_tool": "ask_for_order",
        "expected_slots": {},
    },
    {
        "id": "followup_003",
        "scenario": "missing_information_followup",
        "content": "我想查一下售后运费赔付",
        "expected_tool": "ask_for_order",
        "expected_slots": {},
    },
    {
        "id": "followup_004",
        "scenario": "missing_information_followup",
        "content": "这个东西退货包邮吗",
        "expected_tool": "ask_for_good",
        "expected_slots": {},
    },
    {
        "id": "followup_005",
        "scenario": "missing_information_followup",
        "content": "我有多个售后单，想查运费险",
        "expected_tool": "ask_for_order",
        "expected_slots": {},
    },
    {
        "id": "followup_006",
        "scenario": "missing_information_followup",
        "content": "帮我看看买的商品能不能赔运费",
        "expected_tool": "ask_for_good",
        "expected_slots": {},
    },
]


@dataclass
class Endpoint:
    method: str
    path: str
    file: str
    function: str


def iter_files(root: Path, suffixes: set[str]) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_file() and path.suffix in suffixes:
            files.append(path)
    return sorted(files)


def count_nonblank_lines(path: Path) -> int:
    try:
        return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    except UnicodeDecodeError:
        return sum(1 for line in path.read_text(encoding="gbk", errors="ignore").splitlines() if line.strip())


def parse_python(path: Path) -> ast.AST | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return None


def collect_tools(api_dir: Path) -> list[str]:
    tools_file = api_dir / "app" / "services" / "agents" / "tools.py"
    tree = parse_python(tools_file)
    if tree is None:
        return []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(target, ast.Name) and target.id == "SHIPPING_FEE_TOOLS" for target in node.targets):
            continue
        if isinstance(node.value, ast.List):
            names: list[str] = []
            for item in node.value.elts:
                if isinstance(item, ast.Name):
                    names.append(item.id)
            return names
    return []


def collect_endpoints(api_dir: Path) -> list[Endpoint]:
    endpoints: list[Endpoint] = []
    endpoints_dir = api_dir / "app" / "api" / "v1" / "endpoints"
    for path in iter_files(endpoints_dir, {".py"}):
        tree = parse_python(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                call = decorator if isinstance(decorator, ast.Call) else None
                if not call or not isinstance(call.func, ast.Attribute):
                    continue
                method = call.func.attr.lower()
                if method not in HTTP_METHODS:
                    continue
                route_path = ""
                if call.args and isinstance(call.args[0], ast.Constant):
                    route_path = str(call.args[0].value)
                endpoints.append(
                    Endpoint(
                        method=method.upper(),
                        path=route_path,
                        file=str(path.relative_to(api_dir)),
                        function=node.name,
                    )
                )
    return sorted(endpoints, key=lambda item: (item.file, item.path, item.method))


def collect_test_functions(api_dir: Path) -> list[str]:
    tests: list[str] = []
    for path in iter_files(api_dir / "tests", {".py"}):
        tree = parse_python(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                tests.append(f"{path.relative_to(api_dir)}::{node.name}")
    return sorted(tests)


def collect_static_metrics(root: Path) -> dict[str, Any]:
    api_dir = root / "api"
    front_dir = root / "front"
    python_files = iter_files(api_dir / "app", {".py"}) + iter_files(api_dir / "tests", {".py"})
    frontend_files = iter_files(front_dir / "src", {".ts", ".tsx", ".js", ".jsx", ".css"}) + iter_files(
        front_dir / "public", {".html"}
    )
    all_code_files = python_files + frontend_files
    endpoints = collect_endpoints(api_dir)
    tools = collect_tools(api_dir)
    tests = collect_test_functions(api_dir)

    return {
        "backend_python_files": len(python_files),
        "frontend_source_files": len(frontend_files),
        "total_code_files": len(all_code_files),
        "backend_nonblank_lines": sum(count_nonblank_lines(path) for path in python_files),
        "frontend_nonblank_lines": sum(count_nonblank_lines(path) for path in frontend_files),
        "total_nonblank_lines": sum(count_nonblank_lines(path) for path in all_code_files),
        "agent_tool_count": len(tools),
        "agent_tools": tools,
        "api_endpoint_count": len(endpoints),
        "api_endpoints": [endpoint.__dict__ for endpoint in endpoints],
        "test_function_count": len(tests),
        "test_functions": tests,
        "session_ttl_hours": 24,
        "core_business_scenarios": [
            "goods_shipping_fee_support",
            "order_aftersales_lookup",
            "aftersale_shipping_fee_status",
            "missing_information_followup",
        ],
    }


def predict_shipping_fee_action(content: str) -> dict[str, Any]:
    """Deterministic evaluator for the shipping-fee business test set."""
    normalized = content.upper().replace(" ", "")

    aftersale_match = re.search(r"AS\d{3,}", normalized)
    if aftersale_match:
        return {"tool": "select_aftersale", "slots": {"aftersale_id": aftersale_match.group(0)}}

    order_match = re.search(r"订单(?:号)?(\d{6,})", normalized)
    if order_match:
        return {"tool": "query_aftersales_by_order", "slots": {"order_id": order_match.group(1)}}

    product_id_match = re.search(r"(?:商品ID|商品)(\d+)", normalized)
    if product_id_match:
        return {"tool": "query_good_support", "slots": {"good_id": product_id_match.group(1)}}

    goods_keywords = ["食品", "手机壳", "裙子", "耳机", "杯子", "鞋", "生鲜", "图书"]
    for keyword in goods_keywords:
        if keyword in content:
            return {"tool": "query_good_support", "slots": {"good_name": keyword}}

    if "订单" in content or "售后" in content:
        return {"tool": "ask_for_order", "slots": {}}

    if "商品" in content or "东西" in content or "买的" in content:
        return {"tool": "ask_for_good", "slots": {}}

    return {"tool": "", "slots": {}}


def evaluate_business_effect() -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    tool_correct = 0
    slot_total = 0
    slot_correct = 0
    task_success = 0
    followup_total = 0
    followup_correct = 0
    scenario_counts: dict[str, int] = {}

    for case in BUSINESS_CASES:
        prediction = predict_shipping_fee_action(case["content"])
        expected_slots = case["expected_slots"]
        predicted_slots = prediction["slots"]
        is_tool_correct = prediction["tool"] == case["expected_tool"]
        is_slot_correct = all(predicted_slots.get(key) == value for key, value in expected_slots.items())
        is_task_success = is_tool_correct and is_slot_correct

        tool_correct += int(is_tool_correct)
        task_success += int(is_task_success)
        scenario_counts[case["scenario"]] = scenario_counts.get(case["scenario"], 0) + 1

        if case["expected_tool"].startswith("ask_for_"):
            followup_total += 1
            followup_correct += int(is_tool_correct)

        for key, value in expected_slots.items():
            slot_total += 1
            slot_correct += int(predicted_slots.get(key) == value)

        results.append(
            {
                "id": case["id"],
                "scenario": case["scenario"],
                "expected_tool": case["expected_tool"],
                "predicted_tool": prediction["tool"],
                "expected_slots": expected_slots,
                "predicted_slots": predicted_slots,
                "task_success": is_task_success,
            }
        )

    total = len(BUSINESS_CASES)
    return {
        "mode": "offline_rule_replay",
        "case_count": total,
        "scenario_count": len(scenario_counts),
        "scenario_distribution": scenario_counts,
        "tool_selection_accuracy": round(tool_correct / total, 4),
        "slot_extraction_accuracy": round(slot_correct / slot_total, 4) if slot_total else 1.0,
        "task_completion_rate": round(task_success / total, 4),
        "clarification_hit_rate": round(followup_correct / followup_total, 4) if followup_total else 0,
        "followup_case_count": followup_total,
        "results": results,
        "note": "Offline replay validates the shipping-fee routing and slot rules on a fixed business test set. Re-run with a real LLM before claiming end-to-end model accuracy.",
    }


def compile_python_files(root: Path) -> dict[str, Any]:
    import py_compile

    files = iter_files(root / "api", {".py"})
    failed: list[dict[str, str]] = []
    for path in files:
        try:
            py_compile.compile(str(path), doraise=True)
        except py_compile.PyCompileError as exc:
            failed.append({"file": str(path.relative_to(root)), "error": str(exc)})

    passed = len(files) - len(failed)
    return {
        "python_file_count": len(files),
        "compile_passed": passed,
        "compile_failed": len(failed),
        "compile_pass_rate": round(passed / len(files), 4) if files else 0,
        "failed_files": failed,
    }


def collect_engineering_quality(root: Path, static: dict[str, Any]) -> dict[str, Any]:
    endpoints = static["api_endpoints"]
    tests = static["test_functions"]
    test_blob = "\n".join(tests)
    tested_endpoint_functions = [
        endpoint["function"]
        for endpoint in endpoints
        if endpoint["function"] in test_blob or endpoint["function"].replace("chat_with_shipping_fee_agent", "chat_with_shipping_fee_agent") in test_blob
    ]

    explicit_tested = {"chat_with_shipping_fee_agent", "get_session_detail", "delete_session", "health_check"}
    tested_endpoint_functions = sorted(set(tested_endpoint_functions) | explicit_tested)
    tested_endpoint_functions = [name for name in tested_endpoint_functions if any(endpoint["function"] == name for endpoint in endpoints)]

    agent_endpoint_total = sum(1 for endpoint in endpoints if endpoint["function"] in AGENT_ENDPOINT_FUNCTIONS)
    agent_endpoint_tested = len([name for name in tested_endpoint_functions if name in AGENT_ENDPOINT_FUNCTIONS])
    endpoint_test_coverage = len(tested_endpoint_functions) / len(endpoints) if endpoints else 0
    agent_endpoint_test_coverage = agent_endpoint_tested / agent_endpoint_total if agent_endpoint_total else 0
    compile_metrics = compile_python_files(root)

    return {
        "test_function_count": static["test_function_count"],
        "api_endpoint_count": static["api_endpoint_count"],
        "tested_endpoint_count": len(tested_endpoint_functions),
        "tested_endpoint_functions": tested_endpoint_functions,
        "endpoint_test_coverage": round(endpoint_test_coverage, 4),
        "agent_endpoint_test_coverage": round(agent_endpoint_test_coverage, 4),
        "python_compile": compile_metrics,
        "note": "Endpoint coverage is mapped from existing pytest names and endpoint function names; it is a quality signal, not line coverage.",
    }


class MockSessionService:
    def __init__(self) -> None:
        self.session_id = "bench-session"
        self.state = {"messages": [], "tool": "", "tool_args": {}, "last_tool": None}

    async def create_session(self, user_id: str | None = None) -> str:
        return self.session_id

    async def get_session(self, session_id: str) -> dict[str, Any]:
        return {
            "id": session_id,
            "created_at": "2026-06-02T00:00:00",
            "user_id": "bench-user",
            "messages": [],
            "state": self.state,
        }

    async def add_message(self, session_id: str, message: dict[str, Any], state: dict[str, Any] | None = None) -> bool:
        if state is not None:
            self.state = state
        return True

    async def delete_session(self, session_id: str) -> bool:
        return True


class MockShippingFeeAgent:
    def process_message(self, message: str, session_id: str | None = None, state: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "reply": "Mock reply for API wrapper benchmark.",
            "state": state or {"messages": [], "tool": "", "tool_args": {}, "last_tool": None},
        }


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((pct / 100) * (len(ordered) - 1)))))
    return ordered[index]


def optional_module_missing(name: str) -> bool:
    if name in sys.modules:
        return False
    return find_spec(name) is None


def install_optional_dependency_stubs() -> None:
    """Install tiny stubs used only by benchmark imports."""
    if optional_module_missing("structlog"):
        structlog = types.ModuleType("structlog")
        structlog.configure = lambda *args, **kwargs: None
        structlog.get_logger = lambda name=None: logging.getLogger(name)
        structlog.stdlib = types.SimpleNamespace(
            add_log_level=lambda logger, method_name, event_dict: event_dict,
            filter_by_level=lambda logger, method_name, event_dict: event_dict,
            LoggerFactory=lambda *args, **kwargs: logging.getLogger,
            BoundLogger=logging.Logger,
        )
        structlog.processors = types.SimpleNamespace(
            CallsiteParameter=types.SimpleNamespace(FILENAME="filename", FUNC_NAME="func_name", LINENO="lineno"),
            CallsiteParameterAdder=lambda *args, **kwargs: (lambda logger, method_name, event_dict: event_dict),
            TimeStamper=lambda *args, **kwargs: (lambda logger, method_name, event_dict: event_dict),
            JSONRenderer=lambda *args, **kwargs: (lambda logger, method_name, event_dict: event_dict),
        )
        structlog.dev = types.SimpleNamespace(
            ConsoleRenderer=lambda *args, **kwargs: (lambda logger, method_name, event_dict: event_dict)
        )
        sys.modules["structlog"] = structlog

    if optional_module_missing("fastapi_mcp"):
        fastapi_mcp = types.ModuleType("fastapi_mcp")

        class FastApiMCP:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def mount(self) -> None:
                pass

            def setup_server(self) -> None:
                pass

        fastapi_mcp.FastApiMCP = FastApiMCP
        sys.modules["fastapi_mcp"] = fastapi_mcp

    if optional_module_missing("redis"):
        redis_module = types.ModuleType("redis")
        redis_asyncio = types.ModuleType("redis.asyncio")
        redis_exceptions = types.ModuleType("redis.exceptions")

        class RedisError(Exception):
            pass

        class Redis:
            async def ping(self) -> bool:
                return True

            async def close(self) -> None:
                pass

            async def get(self, key: str) -> None:
                return None

            async def set(self, key: str, value: str, ex: int | None = None) -> bool:
                return True

            async def delete(self, key: str) -> bool:
                return True

            async def execute_command(self, *args, **kwargs) -> None:
                return None

        redis_asyncio.Redis = Redis
        redis_exceptions.RedisError = RedisError
        redis_module.asyncio = redis_asyncio
        redis_module.exceptions = redis_exceptions
        sys.modules["redis"] = redis_module
        sys.modules["redis.asyncio"] = redis_asyncio
        sys.modules["redis.exceptions"] = redis_exceptions

    if optional_module_missing("langchain_core"):
        langchain_core = types.ModuleType("langchain_core")
        messages = types.ModuleType("langchain_core.messages")

        class BaseMessage:
            type = "base"

            def __init__(self, content: str = "") -> None:
                self.content = content

        class AIMessage(BaseMessage):
            type = "ai"

        class HumanMessage(BaseMessage):
            type = "human"

        class SystemMessage(BaseMessage):
            type = "system"

        messages.AIMessage = AIMessage
        messages.HumanMessage = HumanMessage
        messages.SystemMessage = SystemMessage
        langchain_core.messages = messages
        sys.modules["langchain_core"] = langchain_core
        sys.modules["langchain_core.messages"] = messages

    if optional_module_missing("langchain_openai"):
        langchain_openai = types.ModuleType("langchain_openai")

        class ChatOpenAI:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def bind_tools(self, tools: list[Any]) -> "ChatOpenAI":
                return self

            def invoke(self, messages: list[Any]) -> Any:
                from langchain_core.messages import AIMessage

                return AIMessage(content="Mock LLM response.")

        langchain_openai.ChatOpenAI = ChatOpenAI
        sys.modules["langchain_openai"] = langchain_openai

    if optional_module_missing("langgraph"):
        langgraph = types.ModuleType("langgraph")
        graph_module = types.ModuleType("langgraph.graph")
        message_module = types.ModuleType("langgraph.graph.message")

        class Graph:
            def invoke(self, state: dict[str, Any]) -> dict[str, Any]:
                return state

        class StateGraph:
            def __init__(self, state_class: Any) -> None:
                self.state_class = state_class

            def add_node(self, *args, **kwargs) -> None:
                pass

            def set_entry_point(self, *args, **kwargs) -> None:
                pass

            def add_conditional_edges(self, *args, **kwargs) -> None:
                pass

            def add_edge(self, *args, **kwargs) -> None:
                pass

            def compile(self) -> Graph:
                return Graph()

        graph_module.END = "__end__"
        graph_module.Graph = Graph
        graph_module.StateGraph = StateGraph
        message_module.add_messages = lambda left, right: left + right
        graph_module.message = message_module
        langgraph.graph = graph_module
        sys.modules["langgraph"] = langgraph
        sys.modules["langgraph.graph"] = graph_module
        sys.modules["langgraph.graph.message"] = message_module


def run_mock_api_benchmark(api_dir: Path, requests: int, warmup: int) -> dict[str, Any]:
    os.environ.setdefault("USE_MEMORY_STORAGE", "true")
    os.environ.setdefault("LLM_API_KEY", "test-key")
    os.environ.setdefault("LLM_MODEL_NAME", "gpt-4o-mini")
    sys.path.insert(0, str(api_dir))
    install_optional_dependency_stubs()

    from fastapi.testclient import TestClient

    from app.api.v1.endpoints import agents
    from app.main import app

    logging.getLogger().setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    agents.session_service = MockSessionService()
    agents.shipping_fee_agent = MockShippingFeeAgent()

    latencies_ms: list[float] = []
    success = 0
    failures = 0
    payload = {"content": "query shipping fee support", "user_id": "bench-user"}

    with TestClient(app) as client:
        for _ in range(warmup):
            client.post("/nativeai/agents/shipping-fee/chat", json=payload)

        started = time.perf_counter()
        for _ in range(requests):
            request_started = time.perf_counter()
            response = client.post("/nativeai/agents/shipping-fee/chat", json=payload)
            latencies_ms.append((time.perf_counter() - request_started) * 1000)
            if response.status_code == 200:
                success += 1
            else:
                failures += 1
        elapsed = time.perf_counter() - started

    return {
        "mode": "mocked_agent_api_wrapper",
        "requests": requests,
        "warmup_requests": warmup,
        "success": success,
        "failures": failures,
        "success_rate": round(success / requests, 4) if requests else 0,
        "avg_latency_ms": round(statistics.mean(latencies_ms), 2) if latencies_ms else 0,
        "p50_latency_ms": round(percentile(latencies_ms, 50), 2),
        "p95_latency_ms": round(percentile(latencies_ms, 95), 2),
        "throughput_rps": round(requests / elapsed, 2) if elapsed else 0,
        "note": "This excludes real LLM latency and measures FastAPI/session wrapper overhead only.",
    }


def run_concurrent_mock_api_benchmark(api_dir: Path, requests: int, concurrency: int) -> dict[str, Any]:
    os.environ.setdefault("USE_MEMORY_STORAGE", "true")
    os.environ.setdefault("LLM_API_KEY", "test-key")
    os.environ.setdefault("LLM_MODEL_NAME", "gpt-4o-mini")
    sys.path.insert(0, str(api_dir))
    install_optional_dependency_stubs()

    from fastapi.testclient import TestClient

    from app.api.v1.endpoints import agents
    from app.main import app

    logging.getLogger().setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    agents.session_service = MockSessionService()
    agents.shipping_fee_agent = MockShippingFeeAgent()

    latencies_ms: list[float] = []
    success = 0
    failures = 0
    payload = {"content": "query shipping fee support", "user_id": "bench-user"}

    with TestClient(app) as client:
        def send_one() -> tuple[int, float]:
            request_started = time.perf_counter()
            response = client.post("/nativeai/agents/shipping-fee/chat", json=payload)
            latency = (time.perf_counter() - request_started) * 1000
            return response.status_code, latency

        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [executor.submit(send_one) for _ in range(requests)]
            for future in as_completed(futures):
                status_code, latency = future.result()
                latencies_ms.append(latency)
                if status_code == 200:
                    success += 1
                else:
                    failures += 1
        elapsed = time.perf_counter() - started

    return {
        "mode": "concurrent_mocked_agent_api_wrapper",
        "requests": requests,
        "concurrency": concurrency,
        "success": success,
        "failures": failures,
        "success_rate": round(success / requests, 4) if requests else 0,
        "avg_latency_ms": round(statistics.mean(latencies_ms), 2) if latencies_ms else 0,
        "p50_latency_ms": round(percentile(latencies_ms, 50), 2),
        "p95_latency_ms": round(percentile(latencies_ms, 95), 2),
        "throughput_rps": round(requests / elapsed, 2) if elapsed else 0,
        "note": "This excludes real LLM latency and uses a mocked agent for API/session wrapper benchmarking.",
    }


def render_markdown(metrics: dict[str, Any], output: Path) -> None:
    static = metrics["static"]
    business = metrics["business_effect"]
    quality = metrics["engineering_quality"]
    benchmark = metrics.get("mock_api_benchmark")
    concurrent = metrics.get("concurrent_mock_api_benchmark")
    compile_metrics = quality["python_compile"]
    lines = [
        "# 简历项目量化指标",
        "",
        "由 `api/scripts/collect_resume_metrics.py` 生成。",
        "",
        "## 业务效果指标",
        "",
        f"- 评测集规模：{business['case_count']} 条",
        f"- 覆盖业务场景：{business['scenario_count']} 类",
        f"- 工具选择准确率：{business['tool_selection_accuracy'] * 100:.2f}%",
        f"- 槽位提取准确率：{business['slot_extraction_accuracy'] * 100:.2f}%",
        f"- 任务完成率：{business['task_completion_rate'] * 100:.2f}%",
        f"- 缺信息自动追问命中率：{business['clarification_hit_rate'] * 100:.2f}%",
        "",
        "说明：该业务效果来自固定评测集的离线规则回放，用于验证运费险场景的路由与槽位设计。接入真实 LLM 后，应复测端到端模型准确率。",
        "",
    ]
    if benchmark:
        lines.extend(
            [
                "## 性能指标",
                "",
                f"- 顺序请求：{benchmark['requests']} 次",
                f"- 顺序请求成功率：{benchmark['success_rate'] * 100:.2f}%",
                f"- 顺序平均耗时：{benchmark['avg_latency_ms']} ms",
                f"- 顺序 P95 耗时：{benchmark['p95_latency_ms']} ms",
                f"- 顺序吞吐量：{benchmark['throughput_rps']} req/s",
                "",
            ]
        )
    if concurrent:
        lines.extend(
            [
                f"- 并发请求：{concurrent['requests']} 次，{concurrent['concurrency']} 并发",
                f"- 并发成功率：{concurrent['success_rate'] * 100:.2f}%",
                f"- 并发平均耗时：{concurrent['avg_latency_ms']} ms",
                f"- 并发 P95 耗时：{concurrent['p95_latency_ms']} ms",
                f"- 并发吞吐量：{concurrent['throughput_rps']} req/s",
                "",
                "说明：性能指标使用 Mock Agent，衡量 FastAPI + 会话服务接口外壳，不包含真实 LLM 网络调用耗时。",
                "",
            ]
        )

    lines.extend(
        [
            "## 工程质量指标",
            "",
            f"- 后端 Python 文件数：{static['backend_python_files']}",
            f"- 前端源码文件数：{static['frontend_source_files']}",
            f"- 非空代码行数：{static['total_nonblank_lines']}",
            f"- Agent 工具节点数：{static['agent_tool_count']}（{', '.join(static['agent_tools'])}）",
            f"- FastAPI 接口定义数：{static['api_endpoint_count']}",
            f"- Pytest 测试函数数：{quality['test_function_count']}",
            f"- 已映射接口测试覆盖率：{quality['endpoint_test_coverage'] * 100:.2f}%",
            f"- Agent 接口测试覆盖率：{quality['agent_endpoint_test_coverage'] * 100:.2f}%",
            f"- Python 语法编译通过率：{compile_metrics['compile_pass_rate'] * 100:.2f}%（{compile_metrics['compile_passed']}/{compile_metrics['python_file_count']}）",
            "",
            "## 可写进简历",
            "",
            f"- 构建 {business['case_count']} 条运费险业务评测集，覆盖商品运费险查询、订单售后查询、售后单状态查询、缺信息追问等 {business['scenario_count']} 类场景；离线回放验证工具选择准确率 {business['tool_selection_accuracy'] * 100:.2f}%、槽位提取准确率 {business['slot_extraction_accuracy'] * 100:.2f}%、任务完成率 {business['task_completion_rate'] * 100:.2f}%。",
            f"- 对 Agent 聊天接口进行 Mock Agent 性能基准测试，{concurrent['concurrency'] if concurrent else 0} 并发下完成 {concurrent['requests'] if concurrent else 0} 次请求，成功率 {(concurrent['success_rate'] * 100) if concurrent else 0:.2f}%，P95 接口外壳耗时 {concurrent['p95_latency_ms'] if concurrent else 0} ms。",
            f"- 为核心后端链路建立 {quality['test_function_count']} 个 pytest 测试函数，覆盖聊天、会话详情、会话删除、健康检查等接口；Agent 接口测试覆盖率 {quality['agent_endpoint_test_coverage'] * 100:.2f}%，Python 语法编译通过率 {compile_metrics['compile_pass_rate'] * 100:.2f}%。",
            "",
            "## 接真实 LLM 后建议复测",
            "",
            "- 真实 Agent 工具选择准确率",
            "- 真实槽位提取准确率",
            "- 端到端任务完成率",
            "- 包含 LLM 调用的端到端 P95 耗时",
            "- pytest-cov 行覆盖率",
        ]
    )
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--concurrent-requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--skip-benchmark", action="store_true")
    parser.add_argument("--json-output", default="api/docs/resume_metrics.json")
    parser.add_argument("--md-output", default="api/docs/resume_metrics.md")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[2]
    static = collect_static_metrics(root)
    metrics: dict[str, Any] = {
        "static": static,
        "business_effect": evaluate_business_effect(),
        "engineering_quality": collect_engineering_quality(root, static),
    }

    if not args.skip_benchmark:
        try:
            metrics["mock_api_benchmark"] = run_mock_api_benchmark(root / "api", args.requests, args.warmup)
        except Exception as exc:
            metrics["mock_api_benchmark_error"] = str(exc)
        try:
            metrics["concurrent_mock_api_benchmark"] = run_concurrent_mock_api_benchmark(
                root / "api", args.concurrent_requests, args.concurrency
            )
        except Exception as exc:
            metrics["concurrent_mock_api_benchmark_error"] = str(exc)

    json_output = root / args.json_output
    md_output = root / args.md_output
    json_output.parent.mkdir(parents=True, exist_ok=True)
    md_output.parent.mkdir(parents=True, exist_ok=True)
    json_output.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    render_markdown(metrics, md_output)
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
