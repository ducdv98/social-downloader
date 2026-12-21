import type { components } from './openapi.gen';

type Schemas = components['schemas'];

export type ApiRequest = Schemas['ApiRequest'];
export type SuccessResponse = Schemas['SuccessResponse'];
export type ErrorResponse = Schemas['ErrorResponse'];
export type ApiResponse = SuccessResponse | ErrorResponse;
export type ApiStatus = ApiResponse['status'];
export type InstanceInfo = Schemas['InstanceInfoResponse'];
export type SessionResponse = Schemas['SessionResponse'];
export type DownloadMode = Schemas['DownloadMode'];
export type ErrorInfo = Schemas['ErrorInfo'];
export type PickerItem = Schemas['PickerItem'];
export type VideoQuality = Schemas['VideoQuality'];
export type AudioFormat = Schemas['AudioFormat'];
export type AudioBitrate = Schemas['AudioBitrate'];
export type LocalProcessing = Schemas['LocalProcessing'];
export type FileMetadata = Schemas['FileMetadata'];
