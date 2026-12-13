## 变更摘要 (Summary)

- 

## 关联 Issue / 里程碑

- Closes #

## 验证清单 (Validation)

- [ ] 前端类型检查：`pnpm --dir desktop/frontend exec tsc -b`
- [ ] 前端单测：`node --experimental-strip-types --test desktop/frontend/tests/*.test.ts` 与 `node --test desktop/frontend/tests/*.test.mjs desktop/frontend/src/features/delivery/*.test.mjs`
- [ ] 后端测试：`python -m pytest tests/ -q`
- [ ] 启动自检：`python tools/startup_smoke.py`
- [ ] 文档断链检查：`python scripts/check_docs_links.py`
- [ ] 隐私与密钥扫描：`python tools/secret_scan.py --strict-handover`
- [ ] 如涉及用户可见交互、快捷键或成熟度边界，已同步更新 `docs/` 与 `CHANGELOG.md`

## 补充说明 (Notes)

- 
