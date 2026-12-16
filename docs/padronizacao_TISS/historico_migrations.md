# Histórico de migrations — backend/migrations

> Gerado automaticamente por `backend/scripts/local_db/gerar_historico_migrations.py`
> em 2026-12-13 01:42 (produção consultada somente leitura).

Colunas: **arquivo** · **git** (commit mais antigo→mais recente, autor/data do mais antigo, nº commits)
· **prod** (data registrada na `migrations_log` de produção; — = nunca registrada lá)
· **local** (✓ = aplicada no banco local Docker).

| Arquivo | Git (1º commit) | Autor/data 1º commit | Nº commits | migrations_log prod | local |
|---|---|---|---|---|---|
| `0001_initial_schema.sql` | `2174bc4` | 2026-01-10 · diogomat11 | 1 | 2026-02-18 00:14 | ✓ |
| `0002_seed_data.sql` | `2174bc4`→`97643aa` | 2026-01-10 · diogomat11 | 3 | 2026-02-17 23:53 | ✓ |
| `0003_add_carteirinha_fields.sql` | `2174bc4` | 2026-01-10 · diogomat11 | 1 | 2026-02-17 23:53 | ✓ |
| `0004_fix_id_types.sql` | `2174bc4` | 2026-01-10 · diogomat11 | 1 | 2026-02-17 23:53 | ✓ |
| `0005_create_pei_tables.sql` | `ebde210` | 2026-01-21 · Diogo Gomes | 1 | 2026-02-17 23:53 | ✓ |
| `0006_create_pei_triggers.sql` | `26c30ca` | 2026-02-06 · Agenda Hub Deploy | 1 | 2026-02-17 23:53 | ✓ |
| `0007_add_temp_patient_fields.sql` | `26c30ca` | 2026-02-06 · Agenda Hub Deploy | 1 | 2026-02-18 00:14 | ✓ |
| `0008_add_index_job_status.sql` | `26c30ca` | 2026-02-06 · Agenda Hub Deploy | 1 | 2026-02-17 23:53 | ✓ |
| `0009_add_qtde_solicitada.sql` | `8c381f7` | 2026-02-06 · Agenda Hub Deploy | 1 | 2026-02-17 23:53 | ✓ |
| `0010_performance_indexes.sql` | `8c381f7` | 2026-02-06 · Agenda Hub Deploy | 1 | 2026-02-17 23:53 | ✓ |
| `0011_saas_performance_indexes.sql` | `eb7ccd2` | 2026-02-07 · Agenda Hub Deploy | 1 | 2026-02-17 23:53 | ✓ |
| `0012_setup_cron_maintenance.sql` | `9f86fa1` | 2026-02-15 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0013_cancel_stale_pending_jobs.sql` | `9f86fa1` | 2026-02-15 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0014_create_workers_table.sql` | `9f86fa1` | 2026-02-15 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0015_add_worker_error_tracking.sql` | `472d6ad` | 2026-02-15 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0016_auto_restart_stale_workers.sql` | `401f992` | 2026-02-15 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0017_multi_convenio_setup.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0018_job_multi_conv_fields.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0019_priority_rules.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0020_execution_history.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0021_user_convenio.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0022_carteirinha_convenio.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0023_restrict_pei_unimed.sql` | `26c30ca`→`ca57d39` | 2026-02-06 · Agenda Hub Deploy | 2 | 2026-02-17 23:53 | ✓ |
| `0024_add_job_params.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0024_domain_schema.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-02-17 23:53 | ✓ |
| `0024_fix_pei_all_unimed.sql` | `26c30ca`→`ca57d39` | 2026-02-06 · Agenda Hub Deploy | 2 | 2026-02-20 21:09 | ✓ |
| `0025_fix_convenio_data.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-02-18 00:14 | ✓ |
| `0026_user_convenios.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0027_convenio_operacoes.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0028_seed_operacoes.sql` | `ca57d39`→`97643aa` | 2026-02-24 · baldurokkprojetos-clients | 3 | **— nunca registrada** | ✓ |
| `0029_create_clinical_and_scheduling.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0030_update_procedimentos.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0031_agendamentos_triggers.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0032_drop_autorizacao_procedimento.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0033_agendamentos_busca_guia.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0034_drop_trigger_auto_guia.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0035_fix_trigger_status.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0036_fix_guide_linking_rules.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0037_orchestrator_enhancements.sql` | `ca57d39` | 2026-02-24 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0038_orquestracao_jobs.sql` | `aa93672` | 2026-02-26 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0039_add_sessoes_realizadas.sql` | `d279a82` | 2026-04-18 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0040_refactor_carteirinhas.sql` | `d279a82` | 2026-04-18 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0041_add_convenio_digit_rules.sql` | `d279a82` | 2026-04-18 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0042_ipasgo_guide_linking.sql` | `d279a82` | 2026-04-18 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0043_base_guias_status_guia.sql` | — (novo) | — | 0 | **— nunca registrada** | ✓ |
| `0044_ipasgo_regras_validade_terapia.sql` | `d279a82` | 2026-04-18 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0045_revert_terapia_ltrim.sql` | `d279a82` | 2026-04-18 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0046_create_faturamento_lotes.sql` | `d279a82` | 2026-04-18 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0047_unique_guia_terapia_convenio.sql` | `032b59c` | 2026-04-19 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0048_add_op12_ipasgo.sql` | `028b3d4` | 2026-04-23 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0049_add_guia_prestador.sql` | `028b3d4` | 2026-04-23 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0050_create_lotes_convenio.sql` | `0d75dd9` | 2026-04-27 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0051_rename_loteId.sql` | `0d75dd9` | 2026-04-27 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0052_faturamento_conciliacao.sql` | `0d75dd9` | 2026-04-27 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0053_conciliacao_performance_indexes.sql` | `0d75dd9` | 2026-04-27 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0054_protocolo_fichas.sql` | `9da3559` | 2026-05-19 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0055_add_permitir_protocolo.sql` | `9da3559` | 2026-05-19 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0056_add_cod_prestador.sql` | `9da3559` | 2026-05-19 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0057_multi_tenant_user_isolation.sql` | `9da3559` | 2026-05-19 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0058_multi_tenant_isolation_phase2.sql` | `9da3559` | 2026-05-19 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0059_bradesco_setup.sql` | `9da3559` | 2026-05-19 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0060_create_relatorios_medicos_extracao.sql` | `9da3559` | 2026-05-19 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0061_id_paciente_to_text.sql` | `9da3559` | 2026-05-19 · baldurokkprojetos-clients | 1 | 2026-05-21 17:18 | ✓ |
| `0062_fix_trigger_v_id_paciente.sql` | `ca57d39`→`75afe0d` | 2026-02-24 · baldurokkprojetos-clients | 2 | 2026-05-21 17:19 | ✓ |
| `0063_allow_multiple_carteirinhas_per_user.sql` | `2b01ec6` | 2026-06-08 · baldurokkprojetos-clients | 1 | 2026-05-27 01:08 | ✓ |
| `0064_standardize_convenio_operacoes.sql` | `2b01ec6` | 2026-06-08 · baldurokkprojetos-clients | 1 | 2026-05-30 00:45 | ✓ |
| `0065_add_tipo_profissional_to_corpo_clinico.sql` | `2b01ec6` | 2026-06-08 · baldurokkprojetos-clients | 1 | 2026-05-30 00:45 | ✓ |
| `0066_indices_unique_rls.sql` | `2f13740` | 2026-06-14 · baldurokkprojetos-clients | 1 | 2026-06-15 01:08 | ✓ |
| `0067_create_worker_schema.sql` | `2f13740` | 2026-06-14 · baldurokkprojetos-clients | 1 | 2026-06-15 01:08 | ✓ |
| `0068_create_solicitacoes.sql` | `9db72d2` | 2026-07-10 · baldurokkprojetos-clients | 1 | 2026-07-04 15:42 | ✓ |
| `0069_create_protocolo_itens.sql` | `9db72d2` | 2026-07-10 · baldurokkprojetos-clients | 1 | 2026-07-04 15:42 | ✓ |
| `0070_add_registro_ans_to_convenios.sql` | `9db72d2` | 2026-07-10 · baldurokkprojetos-clients | 1 | 2026-07-07 22:15 | ✓ |
| `0071_decouple_worker_public_constraints.sql` | `d1780d2` | 2026-07-10 · baldurokkprojetos-clients | 1 | 2026-07-10 22:06 | ✓ |
| `0072_replicate_convenio_tables_worker.sql` | `e739bd1` | 2026-07-28 · baldurokkprojetos-clients | 1 | 2026-07-14 02:55 | ✓ |
| `0073_aba_clmf_setup.sql` | `e739bd1` | 2026-07-28 · baldurokkprojetos-clients | 1 | 2026-07-23 01:45 | ✓ |
| `0073b_worker_convenio_aba_clmf.sql` | — (novo) | — | 0 | **— nunca registrada** | ✓ |
| `0074_create_motivos_faltas_and_workflow_ops.sql` | `e739bd1` | 2026-07-28 · baldurokkprojetos-clients | 1 | 2026-07-28 22:34 | ✓ |
| `0075_add_modo_execucao_workflow.sql` | `e739bd1` | 2026-07-28 · baldurokkprojetos-clients | 1 | 2026-07-28 22:34 | ✓ |
| `0076_add_workflow_pipeline_flags.sql` | `e739bd1` | 2026-07-28 · baldurokkprojetos-clients | 1 | 2026-07-28 22:34 | ✓ |
| `0077_create_user_convenio_workflows.sql` | `e739bd1` | 2026-07-28 · baldurokkprojetos-clients | 1 | 2026-07-28 22:34 | ✓ |
| `0077b_anchor_users_unidades.sql` | — (novo) | — | 0 | **— nunca registrada** | ✓ |
| `0078_create_unidades_table.sql` | `e739bd1` | 2026-07-28 · baldurokkprojetos-clients | 1 | 2026-07-28 22:34 | ✓ |
| `0079_register_op6_atualizar_rc.sql` | `4ebed63` | 2026-07-31 · baldurokkprojetos-clients | 1 | 2026-07-28 22:34 | ✓ |
| `0080_add_valida_prestador_base_guias.sql` | `4ebed63` | 2026-07-31 · baldurokkprojetos-clients | 1 | 2026-07-28 22:34 | ✓ |
| `0081_backfill_aba_clmf_ops_public.sql` | `4ebed63` | 2026-07-31 · baldurokkprojetos-clients | 1 | 2026-07-28 22:37 | ✓ |
| `0082_dedup_aba_clmf_ops_public.sql` | `4ebed63` | 2026-07-31 · baldurokkprojetos-clients | 1 | 2026-07-28 22:44 | ✓ |
| `0083_corpo_clinico_id_seq_and_crm_columns.sql` | `4ebed63` | 2026-07-31 · baldurokkprojetos-clients | 1 | 2026-07-29 23:12 | ✓ |
| `0084_corpo_clinico_id_profissional_nullable.sql` | `4ebed63` | 2026-07-31 · baldurokkprojetos-clients | 1 | 2026-07-29 23:14 | ✓ |
| `0084b_anchor_convenio_evoluir.sql` | — (novo) | — | 0 | **— nunca registrada** | ✓ |
| `0085_integradores_schema.sql` | `f6d9560` | 2026-08-12 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0086_worker_rename_integrador.sql` | `f6d9560` | 2026-08-12 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0087_user_auth_profiles.sql` | `f6d9560` | 2026-08-12 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0088_matrix_permissions_and_integradores.sql` | `f6d9560` | 2026-08-12 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0089_add_status_to_unidades.sql` | `f6d9560` | 2026-08-12 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0090_create_storage_buckets.sql` | `4f62b33` | 2026-08-13 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0091_performance_composite_indexes.sql` | `88b3646` | 2026-08-13 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0092_integradores_timeout_convenio_mapping.sql` | `88b3646` | 2026-08-13 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0093_register_missing_operations.sql` | `d643ecf` | 2026-08-13 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0094_worker_scaling_and_priorities.sql` | `d643ecf` | 2026-08-13 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0095_fix_trigger_func_vincula_guia.sql` | `ca57d39`→`5181c5b` | 2026-02-24 · baldurokkprojetos-clients | 2 | **— nunca registrada** | ✓ |
| `0096_convenios_prazo_pei_multiprestador.sql` | `31295ae` | 2026-08-27 · baldurokkprojetos-clients | 1 | 2026-08-15 16:39 | ✓ |
| `0097_corpo_clinico_relacoes.sql` | `31295ae` | 2026-08-27 · baldurokkprojetos-clients | 1 | 2026-08-15 16:39 | ✓ |
| `0098_cron_configs.sql` | `31295ae` | 2026-08-27 · baldurokkprojetos-clients | 1 | 2026-08-15 16:39 | ✓ |
| `0099_drop_worker_convenios_views.sql` | `31295ae` | 2026-08-27 · baldurokkprojetos-clients | 1 | 2026-08-15 16:39 | ✓ |
| `0100_vincula_guia_multiprestador.sql` | `31295ae` | 2026-08-27 · baldurokkprojetos-clients | 1 | 2026-08-15 16:39 | ✓ |
| `0100b_anchor_relatorios_clinicos.sql` | — (novo) | — | 0 | **— nunca registrada** | ✓ |
| `0101_create_relatorios_medicos.sql` | `31295ae` | 2026-08-27 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0102_realinha_integradores_public.sql` | `31295ae` | 2026-08-27 · baldurokkprojetos-clients | 1 | 2026-08-26 02:25 | ✓ |
| `0103_catalogo_canonico_operacoes.sql` | `31295ae` | 2026-08-27 · baldurokkprojetos-clients | 1 | 2026-08-26 02:25 | ✓ |
| `0104_indice_fila_sync.sql` | `4672e32` | 2026-08-27 · baldurokkprojetos-clients | 1 | 2026-08-28 01:26 | ✓ |
| `0105_indice_logs_created.sql` | `92dd4df` | 2026-08-27 · baldurokkprojetos-clients | 1 | 2026-08-28 02:11 | ✓ |
| `0106_cron_por_rotina_descricao.sql` | `c40d9be` | 2026-08-27 · baldurokkprojetos-clients | 1 | 2026-08-28 02:38 | ✓ |
| `0107_add_abrev_areas_atuacao.sql` | `f7b5dd8` | 2026-10-18 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0108_op8_relatorios_medicos.sql` | `f7b5dd8` | 2026-10-18 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0109_caesan_integrador.sql` | `f7b5dd8` | 2026-10-18 · baldurokkprojetos-clients | 1 | 2026-09-30 03:19 | ✓ |
| `0110_carteirinha_unique_convenio.sql` | `f7b5dd8` | 2026-10-18 · baldurokkprojetos-clients | 1 | 2026-09-30 03:19 | ✓ |
| `0111_solicitacao_historico_observacoes.sql` | `f7b5dd8` | 2026-10-18 · baldurokkprojetos-clients | 1 | 2026-10-07 20:59 | ✓ |
| `0112_lote_periodo_config.sql` | `0dfc0c2` | 2026-10-18 · baldurokkprojetos-clients | 1 | **— nunca registrada** | ✓ |
| `0113_add_mfa_bradesco.sql` | `d5871f3` | 2026-11-04 · baldurokkprojetos-clients | 1 | 2026-10-22 00:50 | ✓ |
| `0114_recurso_glosa.sql` | `d5871f3` | 2026-11-04 · baldurokkprojetos-clients | 1 | 2026-11-02 21:20 | ✓ |
| `0115_conferencia_faturamento.sql` | `d5871f3` | 2026-11-04 · baldurokkprojetos-clients | 1 | 2026-11-03 18:30 | ✓ |
| `0116_anexar_arquivo_guia.sql` | `37739a8` | 2026-11-25 · baldurokkprojetos-clients | 1 | 2026-11-05 03:48 | ✓ |
| `0117_tem_anexo_faturamento_lotes.sql` | `37739a8` | 2026-11-25 · baldurokkprojetos-clients | 1 | 2026-11-05 10:22 | ✓ |
| `0118_validar_codigo_beneficiario.sql` | `37739a8` | 2026-11-25 · baldurokkprojetos-clients | 1 | 2026-11-05 23:42 | ✓ |
| `0119_anexar_recurso_glosa.sql` | `37739a8` | 2026-11-25 · baldurokkprojetos-clients | 1 | 2026-11-06 17:11 | ✓ |
| `0120_amil_op0_op1.sql` | `37739a8` | 2026-11-25 · baldurokkprojetos-clients | 1 | 2026-11-21 01:23 | ✓ |
| `0121_amil_faturamento_lotes.sql` | `b7bda0d` | 2026-11-30 · baldurokkprojetos-clients | 1 | 2026-11-26 00:13 | ✓ |
| `0122_amil_codigo_por_cbo.sql` | `a41e15b` | 2026-11-30 · baldurokkprojetos-clients | 1 | 2026-12-01 01:48 | ✓ |
| `0123_solicitacao_anexos_guia.sql` | `cb40840` | 2026-12-10 · baldurokkprojetos-clients | 1 | 2026-12-08 19:00 | ✓ |
| `0124_reconcilia_drift_producao.sql` | — (novo) | — | 0 | **— nunca registrada** | ✓ |

## Resumo

- Arquivos no disco: **130**
- Registradas na produção (108 entradas): todas as anteriores a 0124 menos as 16 abaixo; ver tabela.
- Registradas no local: **130**
- Nunca registradas na produção (aplicadas fora do padrão, sem log): **16** — aplicadas diretamente por fora; o diff de schema (0124) prova que seus efeitos existem em produção.
- Reconstruídas neste plano (0043, 0073b, 0077b, 0084b, 0100b) e a reconciliação 0124: 6 arquivos novos, idempotentes, validados como no-op sobre o schema de produção.
