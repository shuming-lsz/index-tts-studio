import ast
from pathlib import Path


def _webui_source():
    webui_path = Path(__file__).resolve().parents[1] / "webui.py"
    return webui_path, webui_path.read_text(encoding="utf-8")


def test_webui_python_source_parses():
    webui_path, source = _webui_source()

    assert compile(source, str(webui_path), "exec") is not None


def test_duration_factor_only_forwarded_to_supported_models():
    webui_path, source = _webui_source()
    tree = ast.parse(source, filename=str(webui_path))
    generation_request = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "generation_request"
    )

    infer_kwargs = next(
        node.value for node in ast.walk(generation_request)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "inference" for target in node.targets)
    )
    assert isinstance(infer_kwargs, ast.Call)
    assert "duration_factor" not in {
        keyword.arg for keyword in infer_kwargs.keywords if keyword.arg is not None
    }

    duration_branch = next(
        node for node in generation_request.body
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "HAS_DURATION_CONTROL"
    )
    forwarded_keys = {
        target.slice.value
        for statement in duration_branch.body
        for target in getattr(statement, "targets", [])
        if isinstance(target, ast.Subscript)
        and isinstance(target.value, ast.Name)
        and target.value.id == "inference"
        and isinstance(target.slice, ast.Constant)
    }
    assert forwarded_keys == {"duration_factor"}
    assert "HAS_DURATION_CONTROL = IS_V25 or IS_KOKORO" in source


def test_duration_factor_control_tracks_model_support():
    webui_path, source = _webui_source()
    tree = ast.parse(source, filename=str(webui_path))

    def assigned_component(statements, component_name):
        return any(
            isinstance(statement, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "duration_factor"
                for target in statement.targets
            )
            and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Attribute)
            and statement.value.func.attr == component_name
            for statement in statements
        )

    duration_control = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "HAS_LANGUAGE_MENU"
        and assigned_component(node.body, "Slider")
    )
    assert assigned_component(duration_control.orelse, "State")
    slider = next(
        statement.value for statement in duration_control.body
        if isinstance(statement, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "duration_factor" for target in statement.targets)
    )
    visibility = next(keyword.value for keyword in slider.keywords if keyword.arg == "visible")
    assert isinstance(visibility, ast.Name) and visibility.id == "HAS_DURATION_CONTROL"
