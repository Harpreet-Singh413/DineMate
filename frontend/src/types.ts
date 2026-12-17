export type SessionStatus = 'awaiting_input' | 'awaiting_confirmation' | 'completed';
export type SessionOutcome = 'served' | 'human_staff' | 'cancelled' | null;
export type MessageKind = 'greeting' | 'reply' | 'confirm' | 'outcome' | 'error';
export type EventStatus = 'info' | 'success' | 'warning' | 'error';

export interface MenuItem {
  name: string;
  stock: number;
}

export interface MenuResponse {
  items: MenuItem[];
  total_stock: number;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: string;
  kind: MessageKind;
  meta?: {
    items?: Record<string, number>;
    outcome?: SessionOutcome;
    cook_retries?: number;
  } | null;
}

export interface WorkflowEvent {
  id: string;
  node: string;
  label: string;
  detail: string;
  status: EventStatus;
  timestamp: string;
}

export interface Session {
  session_id: string;
  table_label: string;
  status: SessionStatus;
  outcome: SessionOutcome;
  prompt: string | null;
  items: Record<string, number>;
  order_attempts: number;
  cook_retries: number;
  messages: ChatMessage[];
  events: WorkflowEvent[];
  created_at: string;
  updated_at: string;
}

export interface SendMessageResponse {
  session: Session;
  menu: MenuResponse;
}

export interface HealthResponse {
  status: 'ok';
  model: string;
  active_sessions: number;
}
