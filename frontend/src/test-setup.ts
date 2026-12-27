import '@testing-library/jest-dom/vitest';
import {vi} from 'vitest';

// The suite renders whole pages in jsdom; on a busy machine (CI, or
// several test files in parallel on few cores) a single render can
// take well over vitest's 5s default and fail on time alone, with no
// assertion ever reached. Give tests room to finish; assertions are
// unchanged, so a real failure still fails.
vi.setConfig({testTimeout: 30000, hookTimeout: 30000});
