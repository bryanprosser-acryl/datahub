import { Icon, Pill, Text, Tooltip, colors } from '@components';
import { Image, Typography } from 'antd';
import cronstrue from 'cronstrue';
import React from 'react';
import styled from 'styled-components/macro';

import { EXECUTION_REQUEST_STATUS_RUNNING } from '@app/ingestV2/executions/constants';
import BaseActionsColumn, { MenuItem } from '@app/ingestV2/shared/components/columns/BaseActionsColumn';
import useGetSourceLogoUrl from '@app/ingestV2/source/builder/useGetSourceLogoUrl';
import { capitalizeFirstLetter } from '@app/shared/textUtil';

const PreviewImage = styled(Image)`
    max-height: 28px;
    width: auto;
    object-fit: contain;
    margin: 0px;
    background-color: transparent;
`;

const TextContainer = styled(Typography.Text)`
    color: ${colors.gray[1700]};
`;

const NameContainer = styled.div`
    display: flex;
    align-items: center;
    gap: 12px;
    width: 100%;
`;

const DisplayNameContainer = styled.div`
    display: flex;
    flex-direction: column;
    max-width: calc(100% - 50px);
`;

const TruncatedText = styled(Text)`
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
`;

interface TypeColumnProps {
    type: string;
    record: any;
}

export function NameColumn({ type, record }: TypeColumnProps) {
    const iconUrl = useGetSourceLogoUrl(type);
    const typeDisplayName = capitalizeFirstLetter(type);

    return (
        <NameContainer>
            {iconUrl && (
                <Tooltip overlay={typeDisplayName}>
                    <PreviewImage preview={false} src={iconUrl} alt={type || ''} />
                </Tooltip>
            )}
            <DisplayNameContainer>
                <TextContainer
                    ellipsis={{
                        tooltip: {
                            title: record.name,
                            color: 'white',
                            overlayInnerStyle: { color: colors.gray[1700] },
                            showArrow: false,
                        },
                    }}
                >
                    {record.name || ''}
                </TextContainer>
                {!iconUrl && typeDisplayName && <TruncatedText color="gray">{typeDisplayName}</TruncatedText>}
            </DisplayNameContainer>
            {record.cliIngestion && (
                <Tooltip title="This source is ingested from the command-line interface (CLI)">
                    <div>
                        <Pill label="CLI" color="blue" size="xs" />
                    </div>
                </Tooltip>
            )}
        </NameContainer>
    );
}

export function ScheduleColumn({ schedule, timezone }: { schedule: string; timezone?: string }) {
    let scheduleText: string;
    try {
        scheduleText = schedule && `Runs ${cronstrue.toString(schedule).toLowerCase()} (${timezone})`;
    } catch (e) {
        scheduleText = 'Invalid cron schedule';
        console.debug('Error parsing cron schedule', e);
    }
    return (
        <TextContainer
            ellipsis={{
                tooltip: {
                    title: scheduleText,
                    color: 'white',
                    overlayInnerStyle: { color: colors.gray[1700] },
                    showArrow: false,
                },
            }}
        >
            {scheduleText}
        </TextContainer>
    );
}

interface ActionsColumnProps {
    record: any;
    setFocusExecutionUrn: (urn: string) => void;
    onExecute: (urn: string) => void;
    onEdit: (urn: string) => void;
    onView: (urn: string) => void;
    onDelete: (urn: string) => void;
}

export function ActionsColumn({
    record,
    onEdit,
    setFocusExecutionUrn,
    onView,
    onExecute,
    onDelete,
}: ActionsColumnProps) {
    const items = [
        {
            key: '0',
            disabled: record.cliIngestion,
            label: (
                <MenuItem
                    onClick={() => {
                        onEdit(record.urn);
                    }}
                >
                    Edit
                </MenuItem>
            ),
        },
        {
            key: '1',
            label: <MenuItem onClick={() => {}}>Edit Ownership</MenuItem>,
        },
        {
            key: '2',
            disabled: !navigator.clipboard,
            label: (
                <MenuItem
                    onClick={() => {
                        navigator.clipboard.writeText(record.urn);
                    }}
                >
                    Copy Urn
                </MenuItem>
            ),
        },
        {
            key: '3',
            disabled: !record.cliIngestion,
            label: (
                <MenuItem
                    onClick={() => {
                        onView(record.urn);
                    }}
                >
                    View
                </MenuItem>
            ),
        },
        {
            key: '4',
            disabled: record.lastExecStatus !== EXECUTION_REQUEST_STATUS_RUNNING,
            label: (
                <MenuItem
                    onClick={() => {
                        setFocusExecutionUrn(record.lastExecUrn);
                    }}
                >
                    Details
                </MenuItem>
            ),
        },
        {
            key: '5',
            label: (
                <MenuItem
                    onClick={() => {
                        onDelete(record.urn);
                    }}
                >
                    <Text color="red">Delete </Text>
                </MenuItem>
            ),
        },
    ];
    return (
        <BaseActionsColumn
            dropdownItems={items}
            extraActions={
                !record.cliIngestion && record.lastExecStatus !== EXECUTION_REQUEST_STATUS_RUNNING ? (
                    <Icon icon="Play" source="phosphor" onClick={() => onExecute(record.urn)} />
                ) : null
            }
        />
    );
}
