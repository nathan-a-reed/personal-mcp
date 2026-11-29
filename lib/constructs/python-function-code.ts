import { execFileSync } from 'node:child_process';
import { cpSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Code, type Runtime } from 'aws-cdk-lib/aws-lambda';

/** Files in the project that are never part of a function bundle. */
const excluded = [
  '.venv',
  '.mypy_cache',
  '.pytest_cache',
  '.ruff_cache',
  '**/__pycache__',
  'tests',
];

/**
 * Lambda code for a uv project: its `src/` packages plus the locked runtime
 * dependencies, installed as `arm64` wheels for the function's Python version.
 * Development dependencies are never bundled. Bundling runs uv on the machine
 * that synthesizes the app, so CI needs uv but not Docker.
 */
export function pythonFunctionCode(projectDir: string, runtime: Runtime): Code {
  const pythonVersion = runtime.name.replace(/^python/, '');

  return Code.fromAsset(projectDir, {
    exclude: excluded,
    bundling: {
      image: runtime.bundlingImage,
      command: ['bash', '-c', 'echo "Install uv to bundle the Python functions." >&2; exit 1'],
      local: {
        tryBundle(outputDir: string): boolean {
          const workDir = mkdtempSync(join(tmpdir(), 'python-function-'));
          const requirements = join(workDir, 'requirements.txt');
          try {
            execFileSync(
              'uv',
              [
                'export',
                '--quiet',
                '--frozen',
                '--no-dev',
                '--no-emit-project',
                '--output-file',
                requirements,
              ],
              { cwd: projectDir, stdio: ['ignore', 'ignore', 'inherit'] },
            );
            execFileSync(
              'uv',
              [
                'pip',
                'install',
                '--quiet',
                '--target',
                outputDir,
                '--python-platform',
                'aarch64-manylinux_2_28',
                '--python-version',
                pythonVersion,
                '--only-binary',
                ':all:',
                '--requirements',
                requirements,
              ],
              { cwd: projectDir, stdio: ['ignore', 'ignore', 'inherit'] },
            );
          } catch (error) {
            if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
              return false;
            }
            throw error;
          } finally {
            rmSync(workDir, { recursive: true, force: true });
          }
          cpSync(join(projectDir, 'src'), outputDir, {
            recursive: true,
            filter: (source) => !source.includes('__pycache__'),
          });
          return true;
        },
      },
    },
  });
}
