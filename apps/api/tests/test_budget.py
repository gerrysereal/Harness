from app.chat.budget import ChatTurn, count_tokens, fit_context_budget
from app.chat.prompt import SYSTEM_PROMPT
from app.security.crypto import decrypt_secret, encrypt_secret


def test_system_prompt_under_400_tokens() -> None:
    assert count_tokens(SYSTEM_PROMPT) < 400


def test_context_budget_never_drops_system_prompt_and_compacts_history() -> None:
    history = [
        ChatTurn(role="user", content=f"Pertanyaan lama nomor {i}: " + ("kata " * 40))
        for i in range(12)
    ]
    res = fit_context_budget(
        history=history,
        context_limit=1024,
        max_output=256,
        margin=128,
    )
    assert res.messages[0].role == "system"
    assert res.messages[0].content == SYSTEM_PROMPT
    assert res.dropped_turns > 0
    assert res.prompt_tokens <= res.budget_tokens
    assert "nomor 11" in res.messages[-1].content


def test_secret_encryption_roundtrip() -> None:
    secret = "sk-test-super-secret-key"
    enc = encrypt_secret(secret)
    assert enc != secret
    assert secret not in enc
    assert decrypt_secret(enc) == secret
