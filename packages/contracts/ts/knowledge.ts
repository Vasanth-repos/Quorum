export type KBDocFormat = 'pdf' | 'markdown' | 'text' | 'html';
export type KBAccessLevel = 'public' | 'customer' | 'internal' | 'restricted';
export type KBDocumentCategory =
  | 'support_policy'
  | 'product_manual'
  | 'troubleshooting_guide'
  | 'faq'
  | 'operational_procedure';
export type KBDocumentStatus = 'ACTIVE' | 'SUPERSEDED' | 'EXPIRED' | 'DELETED';
export type EvidenceStatus = 'COMPLETE' | 'INCOMPLETE' | 'CONFLICTING';
export type FactSource = 'crm' | 'oms' | 'billing' | 'carrier' | 'ticketing' | 'knowledge_base';

export interface KBChunkCitation {
  chunk_id: string;
  document_id: string;
  doc_key: string;
  title: string;
  category: KBDocumentCategory;
  access_level: KBAccessLevel;
  version_number: number;
  policy_version: string;
  clause_id?: string | null;
  section_title?: string | null;
  page_number?: number | null;
  content_hash: string;
  effective_from: string;
  expires_at?: string | null;
  excerpt: string;
  semantic_score: number;
  bm25_score: number;
  rerank_score: number;
  untrusted_data: boolean;
}

export interface MaterialConflict {
  field: string;
  source_a: FactSource;
  value_a: unknown;
  source_b: FactSource;
  value_b: unknown;
  authoritative_source: FactSource;
  reason: string;
}

export interface FactRecord {
  source: FactSource;
  record_id: string;
  retrieved_at: string;
  provenance: string;
  freshness_seconds: number;
  is_stale: boolean;
  source_updated_at?: string | null;
  data: Record<string, unknown>;
  untrusted_data: boolean;
}
