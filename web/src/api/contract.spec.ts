import { expectTypeOf } from 'vitest';
import type {
  ApiRequest,
  ApiResponse,
  ApiStatus,
  ErrorResponse,
  InstanceInfo,
  SessionResponse,
  SuccessResponse,
} from './contract';

// Type-level tests: `ng test` type-checks this file, so a drift between the
// generated types (openapi.gen.ts) and what the client expects fails the run.
// The expected shapes mirror src/social_downloader/api/schemas.py (ADR 0033).

type Answer<S extends ApiStatus> = Extract<ApiResponse, { status: S }>;

describe('API contract', () => {
  it('has exactly the five statuses of POST /', () => {
    expectTypeOf<ApiStatus>().toEqualTypeOf<
      'redirect' | 'tunnel' | 'picker' | 'local-processing' | 'error'
    >();
  });

  it('keeps errors out of the success union', () => {
    expectTypeOf<SuccessResponse['status']>().toEqualTypeOf<
      'redirect' | 'tunnel' | 'picker' | 'local-processing'
    >();
    expectTypeOf<ErrorResponse['status']>().toEqualTypeOf<'error'>();
  });

  it('narrows a redirect and a tunnel to url and filename', () => {
    expectTypeOf<Answer<'redirect'>>().toEqualTypeOf<{
      status: 'redirect';
      url: string;
      filename: string;
    }>();
    expectTypeOf<Answer<'tunnel'>>().toEqualTypeOf<{
      status: 'tunnel';
      url: string;
      filename: string;
    }>();
  });

  it('describes a picker', () => {
    expectTypeOf<Answer<'picker'>['picker'][number]>().toEqualTypeOf<{
      type: 'photo' | 'video' | 'gif';
      url: string;
      thumb?: string;
    }>();
    expectTypeOf<Answer<'picker'>['audio']>().toEqualTypeOf<string | undefined>();
    expectTypeOf<Answer<'picker'>['audioFilename']>().toEqualTypeOf<string | undefined>();
  });

  it('describes an error, with optional context and critical', () => {
    expectTypeOf<ErrorResponse['error']>().toEqualTypeOf<{
      code: string;
      context?: { service?: string; limit?: number };
    }>();
    expectTypeOf<ErrorResponse['critical']>().toEqualTypeOf<boolean | undefined>();
  });

  it('never uses null for a field that may be missing', () => {
    expectTypeOf<null>().not.toExtend<Answer<'picker'>['picker'][number]['thumb']>();
    expectTypeOf<null>().not.toExtend<ErrorResponse['critical']>();
    expectTypeOf<null>().not.toExtend<InstanceInfo['cobalt']['turnstileSitekey']>();
  });

  it('needs only url in a request', () => {
    expectTypeOf<{ url: string }>().toExtend<ApiRequest>();
    expectTypeOf<{ downloadMode: 'audio' }>().not.toExtend<ApiRequest>();
    expectTypeOf<ApiRequest['downloadMode']>().toEqualTypeOf<
      'auto' | 'audio' | 'mute' | undefined
    >();
  });

  it('describes instance info, with every git field optional', () => {
    expectTypeOf<InstanceInfo>().toEqualTypeOf<{
      cobalt: {
        version: string;
        url: string;
        startTime: string;
        turnstileSitekey?: string;
        services: string[];
      };
      git: { commit?: string; branch?: string; remote?: string };
    }>();
  });

  it('describes the session answer', () => {
    expectTypeOf<SessionResponse>().toEqualTypeOf<{ token: string; exp: number }>();
  });
});
