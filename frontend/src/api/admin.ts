// 관리자·로그인 화면에서 새로 붙인 API. 요청 방식(쿠키·오류 문장)은 client.ts 의 http 를 그대로 쓴다.
// 모양은 backend/src/app/routers/admin.py · auth.py · screen_roles.py 기준.
import { http } from '@/api/client'
import type { ISODate, PolicyRule, ScreenPermissions, ScreenRole, UserRef } from '@/api/types'

const enc = encodeURIComponent

// 정책 규칙 적용 방식 (policy_rule.mode). enforce = 실제로 막음·승인, observe = 막지 않고 감사 로그에만 남김, mask = 실행 뒤 응답을 가림
export type PolicyMode = 'enforce' | 'observe' | 'mask' | 'escalate'
export type PolicyRuleWithMode = PolicyRule & { mode?: PolicyMode }

// GET /api/admin/roles: 역할별 활성 사용자 수 (기본 역할 + 직접 만든 화면 역할)
export interface RoleCount {
  role: string
  active_user_count: number
}

// GET /api/admin/mcp-servers/:id/history: 연결 확인 기록 (최신 순)
export interface McpProbe {
  id: number
  server_name: string
  status: string
  latency_ms: number | null
  checked_at: ISODate
}

// POST /api/admin/users/:id/password-reset: 재설정 코드 (한 번만 내려온다)
export interface PasswordResetIssued {
  token: string
  expires_at: ISODate
}
export interface UserDepartments { primary_department_id: number; primary_security_grade: number; department_ids: number[]; department_grades: Record<number, number>; departments: { id: number; name: string }[] }

// 직원 계정 (backend routers/employees.py)
export interface Employee {
  id: number
  login_id: string
  name: string
  dept_id: number
  dept_name: string
  position: string | null
  security_grade: number
  is_active: boolean
  has_password: boolean // 첫 비밀번호를 정했는지
  last_login_at: ISODate | null
  roles: string[] // 기본 역할: admin · dept_head · member
  screen_roles: string[] // 직접 만든 화면 역할
}
// GET /api/admin/users/:id: 비활성화하기 전에 알아야 할 것까지
export interface EmployeeDetail extends Employee {
  impact: { shared_agents: number; personal_agents: number; headed_departments: string[]; pending_approvals: number; scheduled_workflows: number }
}
export interface EmployeeQuery { q?: string; status?: 'active' | 'inactive' | 'all'; dept_id?: number; role?: string; offset?: number }
export type EmployeeCreate = Pick<Employee, 'login_id' | 'name' | 'dept_id' | 'position' | 'security_grade'>
export type EmployeePatch = Partial<Pick<Employee, 'name' | 'dept_id' | 'position' | 'security_grade' | 'is_active'> & { is_admin: boolean; is_dept_head: boolean }>
export interface DepartmentRow { id: number; name: string; head: UserRef | null }

// POST /api/auth/admin/login: 로그인한 사람 (세션은 쿠키로 받는다)
export interface LoginOut {
  login_id: string
  name: string
}

export const adminApi = {
  departments: () => http.get<DepartmentRow[]>('/admin/departments'),
  employees: {
    list: (q: EmployeeQuery) => http.get<{ items: Employee[]; total_count: number }>(`/admin/users${http.qs(q)}`),
    get: (id: number) => http.get<EmployeeDetail>(`/admin/users/${id}`),
    create: (b: EmployeeCreate) => http.post<PasswordResetIssued & { user: Employee }>('/admin/users', b),
    change: (id: number, b: EmployeePatch) => http.patch<Employee>(`/admin/users/${id}`, b),
  },
  roles: () => http.get<RoleCount[]>('/admin/roles'),
  setRuleEnabled: (id: string, enabled: boolean) => http.patch<{ policy_rule_id: string; enabled: boolean }>(`/admin/policy-rules/${enc(id)}`, { enabled }),
  createScreenRole: (name: string, permissions: ScreenPermissions) =>
    http.post<ScreenRole>('/admin/screen-roles', { name, permissions }),
  assignRole: (role: string, userId: number) => http.put<void>(`/admin/screen-roles/${enc(role)}/users/${userId}`, undefined),
  revokeRole: (role: string, userId: number) => http.del(`/admin/screen-roles/${enc(role)}/users/${userId}`),
  mcpHistory: (id: string, limit = 50) => http.get<McpProbe[]>(`/admin/mcp-servers/${enc(id)}/history${http.qs({ limit })}`),
  issuePasswordReset: (userId: number) => http.post<PasswordResetIssued>(`/admin/users/${userId}/password-reset`, {}),
  userDepartments: (userId: number) => http.get<UserDepartments>(`/admin/users/${userId}/departments`),
  setUserDepartments: (userId: number, department_ids: number[], department_grades: Record<number, number>) => http.put<{ primary_department_id: number; department_ids: number[]; department_grades: Record<number, number> }>(`/admin/users/${userId}/departments`, { department_ids, department_grades }),
}

export const MIN_PASSWORD = 12 // 서버 routers/auth.py 의 새 비밀번호 min_length

export const authApi = {
  adminLogin: (login_id: string, password: string) =>
    http.post<LoginOut>('/auth/admin/login', { login_id, password }),
  resetPassword: (token: string, password: string) => http.post<void>('/auth/password-reset', { token, password }),
  changePassword: (current_password: string, new_password: string) => http.post<void>('/auth/password', { current_password, new_password }),
}
