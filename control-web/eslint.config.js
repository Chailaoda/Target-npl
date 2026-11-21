import js from '@eslint/js'
import tseslint from 'typescript-eslint'

/**
 * Real lint, declared in devDependencies: `npm run lint` must work on a clean
 * clone instead of failing with "eslint: command not found".
 *
 * The rule set is deliberately correctness-only. Formatting is not policed
 * here, and the few rules that conflict with the existing React style
 * (hooks-in-conditions, explicit any at the API boundary) stay off.
 */
export default tseslint.config(
  { ignores: ['dist/**', 'node_modules/**', 'tests/**/*.cjs', 'eslint.config.js'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['src/**/*.{ts,tsx}'],
    languageOptions: {
      parserOptions: { ecmaFeatures: { jsx: true } }
    },
    rules: {
      '@typescript-eslint/no-explicit-any': 'off',
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
      'no-empty': ['error', { allowEmptyCatch: true }],
      'no-cond-assign': 'off'
    }
  },
  {
    // Tailwind plugins are published as CommonJS and must be required here.
    files: ['*.config.ts'],
    rules: { '@typescript-eslint/no-require-imports': 'off' }
  }
)
