"""Portable relational source of truth. PostgreSQL in service; SQLite in isolated tests."""
from sqlalchemy import (MetaData, Table, Column, String, Integer, Boolean, JSON,
                        Text, LargeBinary, UniqueConstraint, Index)

metadata = MetaData()

# No dialogue, plan text, child identity or provider credentials in this ledger.
planning_usage = Table('fc_planning_usage', metadata,
    Column('account', String(64), primary_key=True),
    Column('request_id', String(80), primary_key=True),
    Column('day', String(10), nullable=False, index=True),
    Column('state', String(12), nullable=False),
    Column('micro_usd', Integer, nullable=False),
    Column('input_tokens', Integer), Column('output_tokens', Integer))

planning_voice_usage = Table('fc_planning_voice_usage', metadata,
    Column('request_id', String(64), primary_key=True),
    Column('account', String(64), nullable=False, index=True),
    Column('day', String(10), nullable=False, index=True),
    Column('seconds', Integer, nullable=False),
    Column('micro_usd', Integer, nullable=False),
    Column('lease_until', Integer, nullable=False))

families = Table('fc_families', metadata,
    Column('id', String(100), primary_key=True), Column('consent', Boolean, nullable=False),
    Column('consent_version', Integer, nullable=False), Column('version', Integer, nullable=False))
family_preferences = Table('fc_family_preferences', metadata,
    Column('family_id', String(100), primary_key=True),
    Column('language', String(2), nullable=False))
recording_preferences = Table('fc_recording_preferences', metadata,
    Column('family_id', String(100), primary_key=True),
    Column('coaching', Boolean, nullable=False), Column('review', Boolean, nullable=False))
child_profiles = Table('fc_child_profiles', metadata,
    Column('child_id', String(100), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('age', Integer, nullable=False))
entities = Table('fc_entities', metadata,
    Column('id', String(100), primary_key=True), Column('family_id', String(100), nullable=False, index=True),
    Column('kind', String(40), nullable=False), Column('name', Text, nullable=False),
    Column('subject_id', String(100)), Column('origin_job', String(100)),
    Column('active', Boolean, nullable=False), Column('source_refs', JSON, nullable=False))
sessions = Table('fc_sessions', metadata,
    Column('id', String(100), primary_key=True), Column('family_id', String(100), nullable=False, index=True),
    Column('child_id', String(100)), Column('parent_id', String(100), nullable=False),
    Column('topic', Text, nullable=False), Column('status', String(30), nullable=False),
    Column('created_at', String(40), nullable=False), Column('checkpoint', JSON, nullable=False))
saved_plans = Table('fc_saved_plans', metadata,
    Column('id', String(40), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('child_id', String(100), nullable=False),
    Column('version', Integer, nullable=False),
    Column('created_from', String(100), nullable=False),
    Column('starter_id', String(100), nullable=False),
    Column('brief', JSON, nullable=False), Column('source_refs', JSON, nullable=False),
    Column('updated_at', String(40), nullable=False),
    Column('session_id', String(100), unique=True))
planning_drafts = Table('fc_planning_drafts', metadata,
    Column('id', String(40), primary_key=True), Column('family_id', String(100), nullable=False),
    Column('child_id', String(100), nullable=False), Column('anchor', String(160), nullable=False),
    Column('version', Integer, nullable=False), Column('contents', JSON, nullable=False),
    Column('source_refs', JSON, nullable=False), Column('updated_at', String(40), nullable=False),
    UniqueConstraint('family_id', 'child_id', 'anchor', name='fc_planning_draft_anchor'))
sources = Table('fc_sources', metadata,
    Column('id', String(100), primary_key=True), Column('family_id', String(100), nullable=False, index=True),
    Column('external_key', String(240), nullable=False), Column('session_id', String(100)),
    Column('subject_id', String(100)), Column('kind', String(40), nullable=False),
    Column('text', Text, nullable=False), Column('revision', Integer, nullable=False),
    Column('occurred_at', String(40), nullable=False), Column('recorded_at', String(40), nullable=False),
    Column('deleted', Boolean, nullable=False), Column('data', JSON, nullable=False),
    UniqueConstraint('family_id', 'external_key', name='fc_source_external_unique'))
revisions = Table('fc_source_revisions', metadata,
    Column('source_id', String(100), primary_key=True), Column('revision', Integer, primary_key=True),
    Column('family_id', String(100), nullable=False, index=True), Column('record', JSON, nullable=False))
claims = Table('fc_claims', metadata,
    Column('id', String(100), primary_key=True), Column('family_id', String(100), nullable=False, index=True),
    Column('subject_id', String(100)), Column('entity_id', String(100)),
    Column('kind', String(60), nullable=False), Column('text', Text, nullable=False),
    Column('basis', String(30), nullable=False), Column('source_refs', JSON, nullable=False),
    Column('valid_from', String(40)), Column('valid_to', String(40)),
    Column('recorded_at', String(40), nullable=False), Column('active', Boolean, nullable=False),
    Column('origin_job', String(100), nullable=False))
links = Table('fc_links', metadata,
    Column('id', String(100), primary_key=True), Column('family_id', String(100), nullable=False, index=True),
    Column('from_id', String(100), nullable=False), Column('to_id', String(100), nullable=False),
    Column('relation', String(80), nullable=False), Column('basis', String(30), nullable=False),
    Column('source_refs', JSON, nullable=False), Column('active', Boolean, nullable=False),
    Column('origin_job', String(100), nullable=False))
jobs = Table('fc_jobs', metadata,
    Column('id', String(100), primary_key=True), Column('family_id', String(100), nullable=False, index=True),
    Column('scope', String(240), nullable=False), Column('status', String(30), nullable=False),
    Column('attempts', Integer, nullable=False), Column('available_at', String(40), nullable=False),
    Column('lease_until', String(40)), Column('lease_token', String(100)),
    Column('input_version', Integer), Column('error', String(100)), Column('mode', String(60)))
receipts = Table('fc_receipts', metadata,
    Column('family_id', String(100), primary_key=True), Column('event_id', String(240), primary_key=True),
    Column('digest', String(64), nullable=False))
session_digests = Table('fc_session_digests', metadata,
    Column('session_id', String(100), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('sections', JSON, nullable=False))
retention_runs = Table('fc_retention_runs', metadata,
    Column('family_id', String(100), primary_key=True),
    Column('checked_at', String(40), nullable=False))
Index('fc_claim_subject', claims.c.family_id, claims.c.subject_id, claims.c.active)

claim_topics = Table('fc_claim_topics', metadata,
    Column('claim_id', String(100), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('topics', JSON, nullable=False), Column('aliases', JSON, nullable=False))
memory_documents = Table('fc_memory_documents', metadata,
    Column('family_id', String(100), primary_key=True), Column('path', String(300), primary_key=True),
    Column('child_id', String(100), nullable=False), Column('version', String(40), nullable=False),
    Column('frontmatter', JSON, nullable=False), Column('body', Text, nullable=False))

vault_connections = Table('fc_vault_connections', metadata,
    Column('family_id', String(100), primary_key=True),
    Column('binding_id', String(100), nullable=False),
    Column('enabled', Boolean, nullable=False))

inquiry_projects = Table('fc_inquiry_projects', metadata,
    Column('id', String(100), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('child_id', String(100), nullable=False),
    Column('origin_session_id', String(100), nullable=False),
    Column('candidate_id', String(100), nullable=False),
    Column('origin_refs', JSON, nullable=False),
    Column('goal', Text, nullable=False), Column('finish_when', Text, nullable=False),
    Column('created_at', String(40), nullable=False),
    UniqueConstraint('family_id', 'candidate_id', name='fc_project_candidate_unique'))

project_sessions = Table('fc_project_sessions', metadata,
    Column('session_id', String(100), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('project_id', String(100), nullable=False, index=True))

project_steps = Table('fc_project_steps', metadata,
    Column('id', String(100), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('project_id', String(100), nullable=False, index=True),
    Column('ordinal', Integer, nullable=False), Column('kind', String(30), nullable=False),
    Column('source_ref', JSON, nullable=False), Column('next_step', Text),
    UniqueConstraint('project_id', 'ordinal', name='fc_project_step_ordinal_unique'))

project_notes = Table('fc_project_notes', metadata,
    Column('id', String(100), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('project_id', String(100), nullable=False, index=True),
    Column('kind', String(30), nullable=False),
    Column('text', Text, nullable=False),
    Column('recorded_at', String(40), nullable=False),
    Column('milestone_id', String(100)),
    Column('reviewed_step_id', String(100)),
    Column('due_date', String(10)),
    Column('focus', String(30)),
    Column('milestone_met', Boolean, nullable=False))

project_offers = Table('fc_project_offers', metadata,
    Column('id', String(100), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('child_id', String(100), nullable=False),
    Column('template', String(30), nullable=False),
    Column('offered_at', String(40), nullable=False),
    Column('closed', Boolean, nullable=False),
    UniqueConstraint('family_id', 'child_id', 'template', name='fc_project_offer_once'))

project_artifacts = Table('fc_project_artifacts', metadata,
    Column('step_id', String(100), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('project_id', String(100), nullable=False, index=True),
    Column('filename', String(120), nullable=False),
    Column('media_type', String(30), nullable=False),
    Column('digest', String(64), nullable=False),
    Column('content', LargeBinary, nullable=False))

workbench_turns = Table('fc_workbench_turns', metadata,
    Column('id', String(36), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('child_id', String(100), nullable=False),
    Column('chat_id', String(36), nullable=False, index=True),
    Column('created_at', String(40), nullable=False),
    Column('inputs', JSON, nullable=False),
    Column('answers', JSON, nullable=False),
    Column('status', String(20), nullable=False),
    Column('usage', JSON),
    Column('dispatched', Boolean, nullable=False))

workbench_outputs = Table('fc_workbench_outputs', metadata,
    Column('turn_id', String(36), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('chat_id', String(36), nullable=False, index=True),
    Column('preview_id', String(36)),
    Column('digest', String(64)),
    Column('title', String(120)),
    Column('html', Text),
    Column('first_reply_at', String(40)),
    Column('prepared_at', String(40)),
    Column('ready_at', String(40)),
    Column('failed_at', String(40)),
    Column('interacted_at', String(40)))

workbench_projects = Table('fc_workbench_projects', metadata,
    Column('id', String(36), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('child_id', String(100), nullable=False),
    Column('title', String(120), nullable=False),
    Column('created_at', String(40), nullable=False))

workbench_chats = Table('fc_workbench_chats', metadata,
    Column('id', String(36), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('child_id', String(100), nullable=False),
    Column('project_id', String(36), index=True),
    Column('title', String(80), nullable=False),
    Column('created_at', String(40), nullable=False))

workbench_gallery = Table('fc_workbench_gallery', metadata,
    Column('project_id', String(36), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('child_id', String(100), nullable=False),
    Column('preview_id', String(36), nullable=False),
    Column('title', String(120), nullable=False),
    Column('note', Text, nullable=False),
    Column('updated_at', String(40), nullable=False))

workbench_checkins = Table('fc_workbench_checkins', metadata,
    Column('project_id', String(36), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('child_id', String(100), nullable=False))

workbench_onboarding = Table('fc_workbench_onboarding', metadata,
    Column('family_id', String(100), primary_key=True),
    Column('child_id', String(100), primary_key=True),
    Column('version', Integer, nullable=False),
    Column('observation', Text, nullable=False),
    Column('source_id', String(100), index=True),
    Column('parent_wish', Text, nullable=False),
    Column('shared_idea', Text, nullable=False),
    Column('settled', Boolean, nullable=False))

workbench_reminders = Table('fc_workbench_reminders', metadata,
    Column('id', String(36), primary_key=True),
    Column('family_id', String(100), nullable=False, index=True),
    Column('child_id', String(100), nullable=False),
    Column('project_id', String(36), nullable=False),
    Column('chat_id', String(36), nullable=False),
    Column('text', Text, nullable=False),
    Column('preview_ids', JSON, nullable=False),
    Column('due_at', String(40), nullable=False),
    Column('local_time', String(16), nullable=False),
    Column('zone', String(80), nullable=False),
    Column('revision', Integer, nullable=False),
    Column('claimed_at', String(40)),
    Column('closed', Boolean, nullable=False))
