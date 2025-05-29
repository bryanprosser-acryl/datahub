import { useMemo } from 'react';

import { EXECUTOR_TYPE_FIELD, INGESTION_SOURCE_FIELD } from '@app/ingestV2/executions/components/Filters';
import {
    EXECUTOR_TYPE_ALL_VALUE,
    EXECUTOR_TYPE_CLI_VALUE,
} from '@app/ingestV2/shared/components/filters/ExecutorTypeFilter';
import { CLI_EXECUTOR_ID, SYSTEM_INTERNAL_SOURCE_TYPE } from '@app/ingestV2/shared/constants';

import { FacetFilterInput } from '@types';

interface Response {
    filters: FacetFilterInput[];
    hasAppliedFilters: boolean;
}

export default function useFilters(appliedFilters: Map<string, string[]>, hideSystemSources: boolean): Response {
    return useMemo(() => {
        let hasAppliedFilters = false;
        const filters: FacetFilterInput[] = [];

        if (hideSystemSources) {
            filters.push({ field: 'sourceType', values: [SYSTEM_INTERNAL_SOURCE_TYPE], negated: true });
        } else {
            filters.push({ field: 'sourceType', values: [SYSTEM_INTERNAL_SOURCE_TYPE] });
        }

        const executorType = appliedFilters.get(EXECUTOR_TYPE_FIELD)?.[0];
        if (executorType && executorType !== EXECUTOR_TYPE_ALL_VALUE) {
            filters.push({
                field: 'executorId',
                values: [CLI_EXECUTOR_ID],
                negated: executorType !== EXECUTOR_TYPE_CLI_VALUE,
            });
            hasAppliedFilters = true;
        }

        const sourceUrns = appliedFilters.get(INGESTION_SOURCE_FIELD);
        if (sourceUrns && sourceUrns.length > 0) {
            filters.push({
                field: INGESTION_SOURCE_FIELD,
                values: sourceUrns,
            });
            hasAppliedFilters = true;
        }

        return { filters, hasAppliedFilters };
    }, [appliedFilters, hideSystemSources]);
}
