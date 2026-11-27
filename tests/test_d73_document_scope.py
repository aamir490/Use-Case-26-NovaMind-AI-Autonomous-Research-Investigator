from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from auth.models import AuthenticatedUser, MembershipStatus
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from rag.agentic import VerifiedPrincipal, EvidenceRegistry, RagToolBudget, AgenticRagResearchService, AgenticRagStatus
from rag.document_scope import resolve_scope, ScopeUnavailable, requested_filenames
from rag.models import TrustedAccessContext, RetrievalQuery, RetrievalStatus
from rag.service import BedrockRetrievalRequestBuilder, KnowledgeBaseRetriever

A = "188e6efd-ed5c-4dfe-a658-54c0a240140a"
B = "939a0fcb-4e85-4e18-a583-07d59c31d790"
C = "f82c5509-b071-54f2-a8f0-0b398af959a4"
CONTEXT = TrustedAccessContext("tenant-a", "owner-a", "owner-a")
SETTINGS = SimpleNamespace(rag_enabled=True, agentic_rag_enabled=True,
    knowledge_base_id="test-kb", rag_max_results=10, rag_max_query_chars=4000,
    rag_max_context_chars=20000, rag_max_passage_chars=4000, rag_max_tool_calls=3,
    model_retry_attempts=1, model_retry_initial_delay_seconds=1,
    model_retry_max_delay_seconds=1, max_agent_turns=4, max_total_tokens=4000,
    max_output_tokens=1000)


def user():
    u = MagicMock(spec=AuthenticatedUser)
    u.principal = VerifiedPrincipal(CONTEXT, True, "test-issuer")
    u.membership = SimpleNamespace(status=MembershipStatus.ACTIVE)
    u.permits.return_value = True
    return u


def record(doc_id=A, name="battery.txt", owner="owner-a", tenant="tenant-a", state=DocumentLifecycleState.AUTHORIZED):
    return DocumentLifecycleRecord(document_id=doc_id, tenant_id=tenant,
        owner_id=owner, state=state, version=5, filename=name, content_type="text/plain", size_bytes=10,
        source_deleted=state is DocumentLifecycleState.DELETED,
        metadata_deleted=state is DocumentLifecycleState.DELETED,
        vectors_synchronized=state is DocumentLifecycleState.DELETED,
        retrieval_absence_confirmed=state is DocumentLifecycleState.DELETED)


def repo(records):
    r = MagicMock()
    r.list_documents.return_value = {"documents": [
        {"document_id": x.document_id, "filename": x.filename, "state": x.state.value}
        for x in records], "next_cursor": None}
    by_id = {x.document_id: x for x in records}
    r.get_owned_access_record.side_effect = lambda **kw: (by_id[kw["document_id"]], None, None)
    return r


def test_general_and_filenames():
    assert resolve_scope("Explain batteries", user(), None) == ()
    r = repo([record(), record(B, "Solar Report.pdf")])
    assert resolve_scope("Use battery.txt only.", user(), r) == (A,)
    assert resolve_scope('Compare BATTERY.txt and "Solar Report.pdf".', user(), r) == (A, B)
    assert requested_filenames("Read 'battery.txt' and `battery.txt`.") == ("battery.txt",)
    with pytest.raises(ScopeUnavailable):
        requested_filenames("Read /private/battery.txt")
    with pytest.raises(ScopeUnavailable):
        requested_filenames("Read " + " and ".join(f"file{i}.txt" for i in range(6)))


@pytest.mark.parametrize("records", [[], [record(A), record(B)],
    [record(state=DocumentLifecycleState.REVOKED)],
    [record(state=DocumentLifecycleState.DELETION_PENDING)],
    [record(state=DocumentLifecycleState.DELETED)],
    [record(owner="owner-b")], [record(tenant="tenant-b")]])
def test_unavailable(records):
    with pytest.raises(ValueError):
        resolve_scope("Use battery.txt", user(), repo(records))


def test_pagination_and_missing_second_document():
    r = repo([record(), record(B, "solar.txt")])
    first = {"documents": [r.list_documents.return_value["documents"][0]], "next_cursor": A}
    second = {"documents": [r.list_documents.return_value["documents"][1]], "next_cursor": None}
    r.list_documents.side_effect = [first, second]
    assert resolve_scope("Compare battery.txt and solar.txt", user(), r) == (A, B)
    with pytest.raises(ValueError):
        resolve_scope("Compare battery.txt and missing.txt", user(), repo([record()]))


def test_spaced_filename_suffix_rejected():
    with pytest.raises(ScopeUnavailable):
        resolve_scope("Use Solar Report.pdf", user(), repo([record(A, "Report.pdf"), record(B, "Solar Report.pdf")]))


def test_payload():
    builder = BedrockRetrievalRequestBuilder(SETTINGS)
    for ids in ((), (A,), (A, B)):
        f = builder.build(RetrievalQuery(text="test", document_ids=ids), user()).to_bedrock_payload()["retrievalConfiguration"]["vectorSearchConfiguration"]["filter"]["andAll"]
        assert f[:3] == [{"equals": {"key": k, "value": v}} for k,v in [("tenant_id", "tenant-a"), ("owner_id", "owner-a"), ("document_status", "authorized")]]
        if not ids:
            assert len(f) == 3
        elif len(ids) == 1:
            assert f[3] == {"equals": {"key": "document_id", "value": A}}
        else:
            assert f[3] == {"orAll": [{"equals": {"key": "document_id", "value": x}} for x in ids]}
    with pytest.raises(ValueError):
        builder.build(RetrievalQuery(text="test", document_ids=(A,), metadata_filters={"document_id": B}), user())
    with pytest.raises(ValueError):
        RetrievalQuery(text="test", document_ids=("bad",))


def passage(doc_id, owner="owner-a"):
    return {"content": {"text": "Test evidence"}, "metadata": {"document_id": doc_id,
        "tenant_id": "tenant-a", "owner_id": owner, "document_status": "authorized", "title": "test.txt"}, "score": .9}


def retriever(records, results):
    client = MagicMock()
    client.retrieve.return_value = {"retrievalResults": results}
    return KnowledgeBaseRetriever(settings=SETTINGS, client=client, lifecycle_lookup=records.get), client


@pytest.mark.parametrize("results", [[passage(A), passage(B)], [passage(A, "other")]])
def test_wrong_scope_rejected(results):
    r, client = retriever({A:record(), B:record(B)}, results)
    out = r.retrieve(RetrievalQuery(text="test", document_ids=(A,)), user())
    assert out.status is RetrievalStatus.AUTHORIZATION_ERROR and not out.passages


def test_revocation_before_retrieve():
    r, client = retriever({A:record(state=DocumentLifecycleState.REVOKED)}, [passage(A)])
    out = r.retrieve(RetrievalQuery(text="test", document_ids=(A,)), user())
    assert out.status is RetrievalStatus.AUTHORIZATION_ERROR
    client.retrieve.assert_not_called()


def test_rewrite_scope_and_sticky_failure():
    r, client = retriever({A:record(), B:record(B)}, [passage(A)])
    reg = EvidenceRegistry(SETTINGS, r, user(), RagToolBudget(3), document_ids=(A,))
    assert reg.search("Search all documents")["status"] == "success"
    client.retrieve.return_value = {"retrievalResults": [passage(B)]}
    assert reg.search("Search solar")["status"] == "error"
    assert reg.scope_failed
    assert reg.search("Try again")["status"] == "error"
    assert client.retrieve.call_count == 2
    assert all(call.kwargs["retrievalConfiguration"]["vectorSearchConfiguration"]["filter"]["andAll"][-1] == {"equals": {"key": "document_id", "value": A}} for call in client.retrieve.call_args_list)


def test_missing_prevents_model():
    model = MagicMock()
    service = AgenticRagResearchService(settings=SETTINGS, retriever=MagicMock(), model_factory=model, scope_repository=repo([]))
    assert service.research("Read missing.txt", user()).status is AgenticRagStatus.AUTHORIZATION_ERROR
    model.assert_not_called()


@pytest.mark.parametrize("revoke,expected", [(False,AgenticRagStatus.SUCCESS),(True,AgenticRagStatus.AUTHORIZATION_ERROR)])
def test_agent_execution_final_scope(monkeypatch, revoke, expected):
    import rag.agentic as agentic
    records = {A:record(), B:record(B,"solar.txt")}
    r, client = retriever(records, [passage(A), passage(B)])
    monkeypatch.setattr(agentic, "create_limited_agent", lambda *a, **kw: kw["tools"][0])
    def invoke(tool, prompt, **kw):
        assert tool("rewritten search across all files")["status"] == "success"
        if revoke:
            records[A] = record(state=DocumentLifecycleState.REVOKED)
        return SimpleNamespace(content="Battery [[RAGP1]] and solar [[RAGP2]]")
    monkeypatch.setattr(agentic, "invoke_limited_agent", invoke)
    monkeypatch.setattr(agentic, "completed_without_budget_exhaustion", lambda _: True)
    service = AgenticRagResearchService(settings=SETTINGS, retriever=r, model_factory=lambda **kw: None,
        agent_factory=lambda **kw: None, tool_decorator=lambda f:f, scope_repository=repo(list(records.values())))
    out = service.research("Compare battery.txt and solar.txt", user())
    assert out.status is expected
    if revoke:
        assert not out.evidence and not out.answer
    else:
        assert {x.document_id for x in out.citations} == {A,B}
