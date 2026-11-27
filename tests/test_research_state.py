from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from research_state import ResearchJob, VerificationStatus


def test_research_jobs_do_not_share_notes_under_concurrency() -> None:
    job_a = ResearchJob()
    job_b = ResearchJob()
    barrier = Barrier(2)

    def add_notes(job: ResearchJob, label: str) -> list[str]:
        barrier.wait()
        return [
            job.add_note(
                source=f"https://{label}.example",
                finding=f"{label}-{index}",
                evidence="evidence",
            ).note_id
            for index in range(20)
        ]

    with ThreadPoolExecutor(max_workers=2) as executor:
        future_a = executor.submit(add_notes, job_a, "alpha")
        future_b = executor.submit(add_notes, job_b, "beta")
        ids_a = future_a.result()
        ids_b = future_b.result()

    assert len(job_a.notes()) == 20
    assert len(job_b.notes()) == 20
    assert set(ids_a).isdisjoint(ids_b)
    assert {note.finding.split("-")[0] for note in job_a.notes()} == {"alpha"}
    assert {note.finding.split("-")[0] for note in job_b.notes()} == {"beta"}


def test_verification_is_bound_to_exact_note_id() -> None:
    job = ResearchJob()
    first = job.add_note(source="https://one.example", finding="same", evidence="one")
    second = job.add_note(source="https://two.example", finding="same", evidence="two")

    job.set_verification(
        second.note_id,
        status=VerificationStatus.SUPPORTED,
        explanation="exact match",
        method="test",
    )

    assert first.verification_status is VerificationStatus.PENDING
    assert second.verification_status is VerificationStatus.SUPPORTED
