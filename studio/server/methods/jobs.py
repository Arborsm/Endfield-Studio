"""job.* methods: uniform job query/cancellation."""
from __future__ import annotations

from studio.server.context import ServerContext
from studio.server.rpc import invalid_params


def register(registry: dict) -> None:

    def job_status(ctx: ServerContext, params):
        job_id = (params or {}).get('jobId') if isinstance(params, dict) else None
        if job_id:
            job = ctx.jobs.get(str(job_id))
            if job is None:
                raise invalid_params(f'unknown job: {job_id}')
            summary = job.summary()
            summary['logTail'] = list(job.log_ring[-80:])
            return {'job': summary}
        return {'jobs': ctx.jobs.list_jobs()}

    def job_cancel(ctx: ServerContext, params):
        job_id = str((params or {}).get('jobId') or '')
        if not job_id:
            raise invalid_params('job.cancel requires "jobId"')
        return {'cancelled': ctx.jobs.cancel(job_id)}

    def job_clear_finished(ctx: ServerContext, params):
        return {'cleared': ctx.jobs.clear_finished()}

    registry['job.status'] = job_status
    registry['job.cancel'] = job_cancel
    registry['job.clearFinished'] = job_clear_finished
