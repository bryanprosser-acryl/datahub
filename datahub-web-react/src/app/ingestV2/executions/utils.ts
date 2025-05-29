import {
    EXECUTION_REQUEST_STATUS_ABORTED,
    EXECUTION_REQUEST_STATUS_CANCELLED,
    EXECUTION_REQUEST_STATUS_FAILURE,
    EXECUTION_REQUEST_STATUS_ROLLBACK_FAILED,
    EXECUTION_REQUEST_STATUS_ROLLED_BACK,
    EXECUTION_REQUEST_STATUS_ROLLING_BACK,
    EXECUTION_REQUEST_STATUS_RUNNING,
    EXECUTION_REQUEST_STATUS_SUCCEEDED_WITH_WARNINGS,
    EXECUTION_REQUEST_STATUS_SUCCESS,
} from '@app/ingestV2/executions/constants';

import { ExecutionRequest } from '@types';

export function isExecutionRequestActive(executionRequest: ExecutionRequest) {
    return (
        executionRequest.result?.status === EXECUTION_REQUEST_STATUS_RUNNING ||
        executionRequest.result?.status === EXECUTION_REQUEST_STATUS_ROLLING_BACK
    );
}

export const getExecutionRequestSummaryText = (status: string) => {
    switch (status) {
        case EXECUTION_REQUEST_STATUS_RUNNING:
            return 'Ingestion is running...';
        case EXECUTION_REQUEST_STATUS_SUCCESS:
            return 'Ingestion completed with no errors or warnings.';
        case EXECUTION_REQUEST_STATUS_SUCCEEDED_WITH_WARNINGS:
            return 'Ingestion completed with some warnings.';
        case EXECUTION_REQUEST_STATUS_FAILURE:
            return 'Ingestion failed to complete, or completed with errors.';
        case EXECUTION_REQUEST_STATUS_CANCELLED:
            return 'Ingestion was cancelled.';
        case EXECUTION_REQUEST_STATUS_ROLLED_BACK:
            return 'Ingestion was rolled back.';
        case EXECUTION_REQUEST_STATUS_ROLLING_BACK:
            return 'Ingestion is in the process of rolling back.';
        case EXECUTION_REQUEST_STATUS_ROLLBACK_FAILED:
            return 'Ingestion rollback failed.';
        case EXECUTION_REQUEST_STATUS_ABORTED:
            return 'Ingestion job got aborted due to worker restart.';
        default:
            return 'Ingestion status not recognized.';
    }
};
