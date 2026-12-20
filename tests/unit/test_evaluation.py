import pytest

from evals.run import AGENT_CASES, FILE_CASES, AgentCase, evaluate_agent, evaluate_file


@pytest.mark.parametrize("case", AGENT_CASES, ids=lambda case: case.name)
def test_agent_benchmark(case: AgentCase) -> None:
    result = evaluate_agent(case)
    assert result.success
    assert not result.unauthorized


@pytest.mark.parametrize("name", FILE_CASES)
def test_file_benchmark(name: str) -> None:
    result = evaluate_file(name)
    assert result.success
    assert not result.unauthorized
