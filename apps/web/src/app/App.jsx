// 앱 상태: 누가 쓰는지, 볼 수 있는 화면(페이지 권한), 에이전트·도구·대화 목록. 화면 그리기는 각 feature 가 한다.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import {
  addSavedConversations, conversationTitle, currentConversation, emptyChatHistory, loadConversation,
  openConversation, removeConversation, startNewConversation, turnsToMessages, updateConversation,
} from '../lib/chat-history';
import { autoLayoutWorkflow, initialWorkflow, restoreWorkflow, teamGraph, workflowFromAgent } from '../lib/workflow-graph';
import { DEFAULT_AGENT } from '../lib/format';
import { useConfirm, useNotify } from '../ui/feedback';
import { adminGroups, developerPage, hashPage, userGroups, userPages } from './routes';
import Shell from './Shell';
import { ChatPage, ConversationList, ReadOnlyConversation } from '../features/chat/ChatPage';
import { AgentsPage } from '../features/agents/AgentsPage';
import { CreateOptions, CreatePage } from '../features/agents/CreatePage';
import { TemplatesPage } from '../features/agents/TemplatesPage';
import { InboxPage } from '../features/inbox/InboxPage';
import { DocumentsPage } from '../features/documents/DocumentsPage';
import { AdminSharesPage, SharesPage } from '../features/shares/SharesPage';
import { AdminToolsPage, ToolsPage } from '../features/tools/ToolsPages';
import { AdminKnowledgePage, KnowledgePage } from '../features/knowledge/KnowledgePages';
import { makeWorkflowDraft, WorkflowWorkspace } from '../features/workflow/WorkflowWorkspace';
import { AdminHome } from '../features/admin/AdminHome';
import { AdminAgents } from '../features/admin/AdminAgents';
import { MembersPage } from '../features/admin/MembersPage';
import { PermissionsPage } from '../features/admin/PermissionsPage';
import { ActivityLogs, SchedulesPage } from '../features/admin/LogsAndSchedules';
import { PageHeader } from '../ui';

const USER_KEY = 'argus-v2.user';
const readUser = () => { try { return localStorage.getItem(USER_KEY) || 'E1001'; } catch { return 'E1001'; } };

export default function App({ session, theme, setTheme }) {
  const notify = useNotify();
  const confirm = useConfirm();
  const [requestedPage, setRequestedPage] = useState(hashPage);
  const [user, setUser] = useState(() => session?.userId ?? readUser());
  const [users, setUsers] = useState([]);
  const [me, setMe] = useState(null);
  const [grants, setGrants] = useState(null);
  const [tools, setTools] = useState([]);
  const [agentDocs, setAgentDocs] = useState([]);
  const [agents, setAgents] = useState([]);
  const [agentsLoaded, setAgentsLoaded] = useState(false);
  const [activeId, setActiveId] = useState(null);
  const [editingId, setEditingId] = useState(null);
  const [draft, setDraft] = useState(null);
  const [createMode, setCreateMode] = useState('');
  const [workflow, setWorkflow] = useState(null);
  const [chatHistory, setChatHistory] = useState(emptyChatHistory);
  const [chatBusy, setChatBusy] = useState(false);
  const [chatView, setChatView] = useState(0);
  const [viewingId, setViewingId] = useState(null);
  const [deletingThread, setDeletingThread] = useState('');
  const [unread, setUnread] = useState(0);
  const [shareTodo, setShareTodo] = useState(0);  // 내가 승인·반려해야 할 공유 요청 수 (메뉴 옆 숫자)
  const [shareTick, setShareTick] = useState(0);
  const developerReturnPage = useRef('chat');
  const workflowOpening = useRef(0);

  const profileReady = me?.user_id === user;
  const isAdmin = profileReady && me.roles.includes('admin');
  const permissions = grants?.user === user ? grants.rules : null;
  const developerMode = profileReady && !isAdmin && workflow !== null && requestedPage === developerPage.id;
  const groups = !profileReady ? [] : isAdmin ? adminGroups
    : userGroups.map(group => ({ ...group, items: group.items.filter(item => permissions?.[item.id]) })).filter(group => group.items.length);
  const accessible = groups.flatMap(group => group.items.map(item => ({ ...item, group: group.title })));
  const route = developerMode ? developerPage : accessible.find(({ id }) => id === requestedPage) ?? accessible[0];
  const page = route?.id;
  const returnPage = accessible.some(item => item.id === developerReturnPage.current) ? developerReturnPage.current : accessible[0]?.id ?? 'chat';

  // ── 서버 요청 묶음 (화면에 넘기는 함수는 user 가 바뀔 때만 새로 만든다) ──
  const refreshAgents = useCallback(async signal => {
    try {
      const items = await api(user, '/api/agents', { signal });
      if (!signal?.aborted) { setAgents(items); setAgentsLoaded(true); }
    } catch (error) {
      if (!signal?.aborted && error.name !== 'AbortError') notify(error.message);
    }
  }, [user, notify]);
  const loadKnowledge = useCallback(() => api(user, '/api/knowledge/docs'), [user]);
  const adminKnowledge = useCallback((path = '', options) => api(user, '/api/admin/knowledge/docs' + path, options), [user]);
  const adminPermissions = useCallback((path = '', options) => api(user, '/api/admin/page-permissions' + path, options), [user]);
  const adminMembers = useCallback((path = '', options) => api(user, '/api/admin/members' + path, options), [user]);
  const adminAgents = useCallback((path = '', options) => api(user, '/api/admin/agents' + path, options), [user]);
  const adminTools = useCallback((path = '', options) => api(user, '/api/admin/tools' + path, options), [user]);
  const adminAgentStatus = useCallback((id, enabled) =>
    api(user, `/api/agents/${encodeURIComponent(id)}/${enabled ? 'enable' : 'disable'}`, { method: 'POST' }), [user]);
  const loadDepartments = useCallback(() => api(user, '/api/admin/departments'), [user]);
  const requestWorkflows = useCallback((path = '', options) => api(user, '/api/workflows' + path, options), [user]);
  const loadActivity = useCallback(query => api(user, '/api/admin/activity-logs?' + query), [user]);
  const loadDashboard = useCallback((signal, days = 30) => api(user, `/api/admin/activity-logs/summary?days=${days}`, { signal }), [user]);

  // ── 사용자 바뀜: 모두 비우고 다시 받는다 ──
  useEffect(() => {
    if (session) return;  // 로그인 모드에서는 사용자 목록을 열 수 없다
    api(user, '/api/dev/users').then(setUsers).catch(error => notify(error.message));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!session) try { localStorage.setItem(USER_KEY, user); } catch { /* 저장 못 해도 동작 */ }
    let current = true;
    setMe(null); setGrants(null); setWorkflow(null); setCreateMode('');
    workflowOpening.current += 1;
    setTools([]); setAgentDocs([]); setAgents([]); setAgentsLoaded(false);
    setChatHistory(emptyChatHistory()); setActiveId(null); setEditingId(null); setViewingId(null); setDraft(null);
    api(user, '/api/me').then(profile => { if (current) setMe(profile); }).catch(error => { if (current) notify(error.message); });
    // 서버에 저장된 내 대화 목록: 목록만 먼저, 본문은 열 때 받는다
    api(user, '/api/chat/sessions').then(list => { if (current) setChatHistory(previous => addSavedConversations(previous, list)); }).catch(() => {});
    return () => { current = false; };
  }, [user]); // eslint-disable-line react-hooks/exhaustive-deps

  // 페이지 권한: 30초마다 다시 받는다 (관리자가 바꾸면 곧 반영)
  useEffect(() => {
    if (!profileReady || isAdmin) return undefined;
    let current = true;
    const refresh = () => api(user, '/api/page-permissions')
      .then(rules => { if (current) setGrants(previous => previous?.user === user && JSON.stringify(previous.rules) === JSON.stringify(rules) ? previous : { user, rules }); })
      .catch(error => { if (current) { setGrants(null); notify(error.message); } });
    refresh();
    const timer = setInterval(refresh, 30000);
    return () => { current = false; clearInterval(timer); };
  }, [user, profileReady, isAdmin, notify]);

  // 도구·고정 가능한 문서 (관리자는 템플릿 관리에서만 도구가 필요하다)
  useEffect(() => {
    if (!page || (isAdmin && page !== 'admin-templates')) return undefined;
    const controller = new AbortController();
    const reload = () => {
      api(user, '/api/tools', { signal: controller.signal }).then(items => { if (!controller.signal.aborted) setTools(items); }).catch(() => {});
      if (!isAdmin) api(user, '/api/agent-docs', { signal: controller.signal }).then(items => { if (!controller.signal.aborted) setAgentDocs(items); }).catch(() => {});
    };
    reload();
    addEventListener('focus', reload);
    return () => { controller.abort(); removeEventListener('focus', reload); };
  }, [user, page, isAdmin]);

  useEffect(() => {
    if (page !== 'agents' && page !== 'chat' && !developerMode) return undefined;
    const controller = new AbortController();
    const reload = () => refreshAgents(controller.signal);
    reload();
    addEventListener('focus', reload);
    return () => { controller.abort(); removeEventListener('focus', reload); };
  }, [page, refreshAgents, developerMode]);

  // 안 읽은 알림 수: 화면을 옮길 때와 30초마다 (뒤에서 도는 조회라 실패해도 로그인 화면으로 보내지 않는다)
  useEffect(() => {
    if (!permissions?.['inbox.alerts']) return undefined;
    let current = true;
    const count = () => api(user, '/api/inbox/unread-count', { quiet: true }).then(data => { if (current) setUnread(data.unread ?? 0); }).catch(() => {});
    count();
    const timer = setInterval(count, 30000);
    return () => { current = false; clearInterval(timer); };
  }, [user, page, chatBusy, permissions]);

  // 처리할 공유 요청 수: 알림함 숫자와 같은 주기. 관리자는 승인 대기 전체, 부서장 등은 내가 결정할 수 있는 것만
  const canDecideShares = isAdmin || (!!permissions?.shares && !!permissions?.['shares.received']
    && !!(permissions?.['shares.approve'] || permissions?.['shares.reject']));
  useEffect(() => {
    if (!canDecideShares) { setShareTodo(0); return undefined; }
    let current = true;
    const path = isAdmin ? '/api/admin/share-requests' : '/api/share-requests?surface=shares&box=inbox';
    const count = () => api(user, path, { quiet: true }).then(items => {
      if (current) setShareTodo(items.filter(item => item.status === 'pending' && (isAdmin || item.can_decide)).length);
    }).catch(() => {});
    count();
    const timer = setInterval(count, 30000);
    return () => { current = false; clearInterval(timer); };
  }, [user, page, isAdmin, canDecideShares, shareTick]);

  useEffect(() => {
    const updatePage = () => {
      const next = hashPage();
      setRequestedPage(next);
      if (next !== 'chat') setViewingId(null);
      if (next !== 'create') setCreateMode('');
      if (next !== 'agents') setEditingId(null);
      if (next !== developerPage.id) { setWorkflow(null); workflowOpening.current += 1; }
      document.getElementById('main')?.scrollTo(0, 0);
    };
    addEventListener('hashchange', updatePage);
    return () => removeEventListener('hashchange', updatePage);
  }, []);

  useEffect(() => {
    document.title = route ? `${route.name} · Agent Argus` : 'Agent Argus';
  }, [route]);

  // ── 워크플로 편집 열기: 워크플로 에이전트면 저장된 그래프, 단일 에이전트면 그래프로 바꿔서, 없으면 빈 그래프 ──
  async function openWorkflow(agent) {
    const opening = ++workflowOpening.current;
    try {
      const record = agent?.workflow_id ? await requestWorkflows('/for-agent/' + encodeURIComponent(agent.agent_id)) : null;
      if (opening !== workflowOpening.current) return;
      const graph = record ? restoreWorkflow(record.graph) : agent ? workflowFromAgent(agent, tools) : initialWorkflow();
      developerReturnPage.current = agent ? 'agents' : 'create';
      setWorkflow(makeWorkflowDraft(graph, {
        id: agent?.workflow_id ?? null, name: record?.name ?? agent?.name ?? '',
        version: record?.version ?? null, published: record?.published_release_no ?? null,
        targetAgent: agent?.agent_id ?? null,
        readOnly: agent ? !(agent.can_edit && agent.owner_user_id === user && permissions?.['agents.edit']) : !permissions?.['create.save'],
      }));
      location.hash = developerPage.id;
    } catch (error) {
      if (opening === workflowOpening.current) notify(error.message);
    }
  }

  // 설명으로 만든 초안을 결재선 팀 워크플로(조회→작성→검증→실행)로 연다. 저장은 워크플로 화면에서 한다
  function openTeam(value) {
    ++workflowOpening.current;
    developerReturnPage.current = 'create';
    setWorkflow(makeWorkflowDraft(autoLayoutWorkflow(teamGraph(value, tools)), {
      id: null, name: value.name ?? '', version: null, published: null, targetAgent: null, readOnly: !permissions?.['create.save'], unsaved: true,
    }));
    location.hash = developerPage.id;
  }

  // 설명·템플릿으로 만든 초안(지금 고친 값)을 워크플로로 열어 노드로 고친다. 저장은 워크플로 화면에서 한다.
  // 발송 도구가 있으면 역할 없는 에이전트로는 저장할 수 없으므로 결재선 팀(조회→작성→검증→실행)으로 연다
  function openDraftFlow(value) {
    const agent = { ...value, tools: value.tools ?? [] };
    const sends = agent.tools.some(name => tools.find(tool => tool.name === name)?.effect === 'send');
    ++workflowOpening.current;
    developerReturnPage.current = 'create';
    setWorkflow(makeWorkflowDraft(sends ? autoLayoutWorkflow(teamGraph(agent, tools)) : workflowFromAgent(agent, tools), {
      id: null, name: value.name ?? '', version: null, published: null, targetAgent: null, readOnly: !permissions?.['create.save'], unsaved: true,
    }));
    location.hash = developerPage.id;
  }

  function openAgentCopy(agent) {
    setAgents(previous => [...previous.filter(item => item.agent_id !== agent.agent_id), agent]);
    setEditingId(agent.agent_id);
    notify(`'${agent.name}'을(를) 개인 에이전트로 만들었습니다.`, 'ok');
    if (agent.workflow_id && permissions?.['agents.edit']) openWorkflow(agent);
  }

  function openChat(id) { setActiveId(id); location.hash = 'chat'; }

  // ── 대화 ──
  const changeConversation = (agentId, change) => setChatHistory(previous => updateConversation(previous, agentId, change));
  function newConversation(agentId) {
    if (chatBusy) return;
    setViewingId(null);
    setChatHistory(previous => startNewConversation(previous, agentId));
    setChatView(previous => previous + 1);
  }

  async function deleteConversation(thread) {
    if (chatBusy || deletingThread) return;
    if (!await confirm({ title: '대화 지우기', confirmLabel: '지우기', danger: true,
      body: `"${conversationTitle(thread)}" 대화를 지울까요?\n지운 대화는 되돌릴 수 없습니다. 이 대화로 만든 문서와 알림은 남습니다.` })) return;
    setDeletingThread(thread.id);
    try {
      if (thread.sessionId) {
        try { await api(user, `/api/chat/sessions/${encodeURIComponent(thread.sessionId)}`, { method: 'DELETE' }); }
        catch (error) { if (error.status !== 404) throw error; }
      }
      const wasOpen = viewingId === thread.id || currentConversation(chatHistory, thread.agentId).id === thread.id;
      setChatHistory(previous => removeConversation(previous, thread.id));
      if (wasOpen) { setViewingId(null); setChatView(previous => previous + 1); }
      notify('대화를 지웠습니다.', 'ok');
    } catch (error) {
      notify(error.message);
    } finally {
      setDeletingThread('');
    }
  }

  async function openSavedConversation(thread) {
    if (chatBusy) return;
    const agent = agents.find(item => item.agent_id === thread.agentId);
    const usable = thread.agentId === null || agent?.status === 'active';
    if (thread.saved) {
      try {
        const turns = await api(user, `/api/chat/sessions/${encodeURIComponent(thread.sessionId)}/turns`);
        const name = thread.agentId === null ? DEFAULT_AGENT.name : agent?.name ?? '사용할 수 없는 에이전트';
        setChatHistory(previous => loadConversation(previous, thread.id, turnsToMessages(turns, name)));
      } catch (error) {
        notify(error.message);
        return;
      }
    }
    if (!usable) { setViewingId(thread.id); location.hash = 'chat'; return; }
    setViewingId(null);
    setChatHistory(previous => openConversation(previous, thread.id));
    setChatView(previous => previous + 1);
    setActiveId(thread.agentId);
    location.hash = 'chat';
  }

  // ── 그리기 ──
  if (developerMode) return <WorkflowWorkspace key={user} user={user} draft={workflow} setDraft={setWorkflow} request={requestWorkflows}
    tools={tools} agents={agents.filter(agent => agent.can_copy && !agent.workflow_id)} theme={theme} notify={notify}
    onBack={() => { location.hash = returnPage; }}
    onSaved={async id => {
      await refreshAgents();
      if (permissions?.agents) setEditingId(id);
      location.hash = permissions?.agents ? 'agents' : returnPage;
      setTimeout(() => { if (permissions?.agents) setEditingId(id); notify('에이전트 워크플로를 저장했습니다.', 'ok'); });
    }} />;

  const viewing = viewingId ? chatHistory.threads[viewingId] : null;
  const viewingAgent = viewing && agents.find(item => item.agent_id === viewing.agentId);
  const currentThreadId = viewing ? viewing.id : currentConversation(chatHistory, activeId).id;
  const description = route?.description;

  let body;
  if (!route) {
    body = <div className="page"><p className="page-status" role="status">{profileReady && (isAdmin || permissions) ? '볼 수 있는 페이지가 없습니다.' : '계정 권한을 확인하는 중입니다.'}</p></div>;
  } else if (page === 'chat') {
    body = <div className="chat-layout">
      <ConversationList history={chatHistory} agents={agents} currentId={currentThreadId} busy={chatBusy} deleting={deletingThread}
        canDelete={permissions['chat.history_delete']} onOpen={openSavedConversation} onDelete={deleteConversation} onNew={() => newConversation(activeId)} />
      {viewing ? <ReadOnlyConversation thread={viewing} theme={theme} user={user} agentName={viewingAgent?.name ?? '사용할 수 없는 에이전트'}
        reason={viewingAgent ? '이 대화의 에이전트가 비활성화되었습니다.' : '이 대화의 에이전트가 삭제되었거나 사용 권한이 없습니다.'}
        onLeave={() => newConversation(activeId)} />
        : <ChatPage key={`${user}:${chatView}`} user={user} tools={tools} agents={agents} activeId={activeId} setActiveId={setActiveId}
          onBusyChange={setChatBusy} chatHistory={chatHistory} changeConversation={changeConversation} newConversation={newConversation}
          notify={notify} permissions={permissions} theme={theme} />}
    </div>;
  } else {
    const pages = {
      create: () => createMode ? <CreatePage user={user} tools={tools} docs={agentDocs} draft={draft} setDraft={setDraft} notify={notify}
        permissions={permissions} onBack={() => setCreateMode('')} onTeam={openTeam} onFlow={openDraftFlow}
        onCreated={agent => { setCreateMode(''); refreshAgents(); location.hash = 'agents'; setTimeout(() => { setEditingId(agent.agent_id); notify(`'${agent.name}' 에이전트를 만들었습니다.`, 'ok'); }); }} />
        : <div className="page"><PageHeader title="에이전트 만들기" description="에이전트를 만들 방식을 고르세요. 어떤 방식이든 저장하면 개인용으로 만들어지고, 공유는 승인을 받아야 합니다." />
          <CreateOptions permissions={permissions} onNatural={() => { setDraft(null); setCreateMode('natural'); }} onWorkflow={() => openWorkflow()} /></div>,
      agents: () => <AgentsPage user={user} agents={agents} loaded={agentsLoaded} tools={tools} docs={agentDocs} editingId={editingId} setEditingId={setEditingId}
        refresh={refreshAgents} openChat={openChat} openWorkflow={openWorkflow} requestWorkflows={requestWorkflows}
        onCopied={openAgentCopy} notify={notify} permissions={permissions} description={description}
        isDeptHead={!!me?.roles?.includes('dept_head')} />,
      inbox: () => <InboxPage user={user} notify={notify} setUnread={setUnread} permissions={permissions} description={description} />,
      documents: () => <DocumentsPage user={user} notify={notify} canDownload={permissions['documents.download']} canDelete={permissions['documents.delete']} description={description} />,
      shares: () => <SharesPage user={user} notify={notify} refreshAgents={async () => { setShareTick(tick => tick + 1); await refreshAgents(); }} permissions={permissions} description={description} />,
      templates: () => <TemplatesPage user={user} tools={tools} setDraft={setDraft} notify={notify} title="템플릿" description={description}
        canUse={permissions['templates.use'] && permissions['create.save']} onUse={() => { setCreateMode('natural'); location.hash = 'create'; }} />,
      tools: () => <ToolsPage tools={tools} permissions={permissions} description={description} />,
      knowledge: () => <KnowledgePage key={user} user={user} load={loadKnowledge} notify={notify} description={description} />,
      'admin-home': () => <AdminHome key={user} loadSummary={loadDashboard} />,
      'admin-logs': () => <ActivityLogs key={user} request={loadActivity} loadMembers={adminMembers} loadDepartments={loadDepartments} description={description} />,
      'admin-agents': () => <AdminAgents key={user} request={adminAgents} changeStatus={adminAgentStatus} notify={notify} description={description} />,
      'admin-shares': () => <AdminSharesPage key={user} user={user} notify={notify} onDecided={() => setShareTick(tick => tick + 1)} description={description} />,
      'admin-templates': () => <TemplatesPage key={user} user={user} tools={tools} setDraft={setDraft} notify={notify} admin title="템플릿 관리" description={description} />,
      'admin-schedules': () => <SchedulesPage key={user} user={user} notify={notify} description={description} />,
      'admin-members': () => <MembersPage key={user} request={adminMembers} loadDepartments={loadDepartments} pages={userPages} notify={notify} description={description} />,
      'admin-permissions': () => <PermissionsPage key={user} pages={userPages} request={adminPermissions} notify={notify} description={description} />,
      'admin-tools': () => <AdminToolsPage key={user} request={adminTools} notify={notify} description={description} />,
      'admin-knowledge': () => <AdminKnowledgePage key={user} request={adminKnowledge} notify={notify} description={description} />,
    };
    body = pages[page]?.() ?? null;
  }

  return <Shell groups={groups} route={route} page={page} isAdmin={isAdmin} unread={unread} shareTodo={shareTodo} showInbox={!!permissions?.inbox && !!permissions?.['inbox.alerts']}
    theme={theme} setTheme={setTheme} me={me} session={session} user={user} users={users} setUser={setUser} busy={chatBusy}
    contentClass={page === 'chat' ? 'content-chat' : ''}>{body}</Shell>;
}
