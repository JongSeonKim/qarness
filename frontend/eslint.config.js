import { existsSync, readdirSync } from 'node:fs'

import js from '@eslint/js'
import pluginQuery from '@tanstack/eslint-plugin-query'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import simpleImportSort from 'eslint-plugin-simple-import-sort'
import { defineConfig, globalIgnores } from 'eslint/config'
import globals from 'globals'
import tseslint from 'typescript-eslint'

/**
 * 폴더 사이의 의존 방향: routes · app → features → domain → ui. api는 ui를 뺀 층이 쓰고, api 자신은 다른 층을
 * 쓰지 않는다. 기능 폴더끼리는 서로 import하지 않는다. 테스트(`__tests__`, `src/test`)는 제한하지 않는다.
 */
const LAYER_MESSAGE = '이 폴더에서 import할 수 없는 층입니다. 프런트엔드 개발 스킬의 계층 규칙을 따릅니다.'
const layer = (...names) => names.map((name) => ({ group: [`@/${name}`, `@/${name}/**`], message: LAYER_MESSAGE }))
const ABOVE_FEATURES = ['app', 'routes', 'routeTree.gen', 'test']
const FEATURES_DIR = new URL('./src/features', import.meta.url)
const FEATURES = existsSync(FEATURES_DIR)
  ? readdirSync(FEATURES_DIR, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
  : []
const boundary = (files, patterns) => ({
  files,
  ignores: ['**/__tests__/**'],
  rules: {
    'no-restricted-imports': [
      'error',
      { patterns: [...patterns, { group: ['../*'], message: '폴더 밖은 @/ 경로로 import합니다.' }] },
    ],
  },
})

export default defineConfig(
  globalIgnores(['dist', 'src/api/schema.gen.ts', 'src/routeTree.gen.ts']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommendedTypeChecked,
      tseslint.configs.stylisticTypeChecked,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
      pluginQuery.configs['flat/recommended'],
    ],
    languageOptions: {
      globals: globals.browser,
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
    plugins: { 'simple-import-sort': simpleImportSort },
    rules: {
      'simple-import-sort/imports': 'error',
      'simple-import-sort/exports': 'error',
      // JSX 이벤트 속성에 Promise를 돌려주는 함수(navigate 등)를 넘기는 것은 허용한다.
      '@typescript-eslint/no-misused-promises': ['error', { checksVoidReturn: { attributes: false } }],
      // 라우터는 loader · beforeLoad에서 redirect · notFound를 던져 흐름을 바꾼다.
      '@typescript-eslint/only-throw-error': [
        'error',
        {
          allow: [
            { from: 'package', package: '@tanstack/router-core', name: 'Redirect' },
            { from: 'package', package: '@tanstack/router-core', name: 'NotFoundError' },
          ],
        },
      ],
      // createLink로 만든 링크 컴포넌트(ui/Button의 LinkButton)도 컴포넌트로 본다.
      'react-refresh/only-export-components': ['error', { allowConstantExport: true, extraHOCs: ['createLink'] }],
    },
  },
  { files: ['**/*.js'], extends: [js.configs.recommended], languageOptions: { globals: globals.node } },
  boundary(['src/api/**'], layer('ui', 'domain', 'features', ...ABOVE_FEATURES)),
  boundary(['src/ui/**'], layer('api', 'domain', 'features', ...ABOVE_FEATURES)),
  boundary(['src/domain/**'], layer('features', ...ABOVE_FEATURES)),
  ...FEATURES.map((feature) =>
    boundary(
      [`src/features/${feature}/**`],
      [
        ...layer(...ABOVE_FEATURES),
        {
          group: ['@/features/**', `!@/features/${feature}`, `!@/features/${feature}/**`],
          message: '다른 기능 폴더는 import하지 않습니다. 함께 쓰는 것은 domain이나 ui로 옮깁니다.',
        },
      ],
    ),
  ),
)
