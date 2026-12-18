// English (en-US) UI strings. Logical keys and placeholders must match zh-CN.ts (a node guard
// asserts this). Display labels only — never used for state/permission decisions.
export default {
  history: {gap: 'Load missing messages between pages', older: 'Load older messages', expired: 'This history position has expired. Reload the latest messages.', failed: 'Could not load earlier messages. Try again.'},
  recovery: {
    prepareFailed: 'Message not sent. Check browser storage permissions and try again.',
    storage: 'Command accepted. Tab state could not be saved. Check the current work before sending again.',
    stale: 'Could not refresh. Displayed data may be out of date.',
    retry: 'Retry read',
    pane: 'This panel could not be displayed. Reload its data to try again.',
    shell: 'The console could not be displayed. Work may still be running. Reload to check progress.',
    reload: 'Reload console',
    unconfirmed: 'Incomplete send receipt. Check the conversation and task progress before sending again.',
  },
  calendar: {retry:'Retry save', unconfirmed:'The save result is unconfirmed. Retry to check the same save before editing its contents.', newEvent:'New event', editEvent:'Edit event', title:'Title', allDay:'All day', timezone:'Shanghai time (UTC+8)', start:'Start', end:'End', endDate:'End date (inclusive)', project:'Project (optional)', noProject:'No linked project', notes:'Notes', save:'Save', saving:'Saving…', cancel:'Cancel', close:'Close', delete:'Delete event', confirmDelete:'Confirm delete', deletePrompt:'Delete this event? The linked project will be kept.', invalid:'Enter a title and check the start and end dates and times.', conflict:'This event was changed or deleted. Close and reopen it before editing.', todayDate:'Today: {{date}}', hint:'Select a date to create an event, an event to edit it, or a count for the full agenda.', unavailable:'Events are unavailable. Refresh after the service is updated.', createOnDay:'{{date}}, create event', showDay_one:'{{date}}, show {{count}} item', showDay_other:'{{date}}, show {{count}} items', count:'{{count}}', continues:'Cont.', projectDate:'Project target date', projectMarker:'Project', emptyDay:'No events on this day.'},
  projectStatus: {active: 'In progress', paused: 'Paused', blocked: 'Blocked', done: 'Done', archived: 'Archived', reopen: 'Reopen', change: 'Project status', reason: 'Reason (optional)', noProjects: 'No projects yet.'},
  overview: {title: 'Overview', machines: 'Connected computers', noMachines: 'No computers connected yet.', projects: 'Project status', calendar: 'Calendar', today: 'Today', weekdays: 'Mon Tue Wed Thu Fri Sat Sun', openProject: 'Open project', previousMonth: 'Previous month', nextMonth: 'Next month', chooseMonth: 'Choose month', calendarHint: 'Select a day to see its projects, or choose a project to set its target date.', selectDay_one: '{{date}}, {{count}} project', selectDay_other: '{{date}}, {{count}} projects', moreProjects: '{{count}} more', noProjectsOnDay: 'No projects scheduled for this day.', chooseProject: 'Choose a project to schedule', scheduleProject: 'Open project to set date', createProjectFirst: 'Create a project first, then set its target date.'},
  projectTargetDate: {label: 'Target date', clear: 'Clear', confirmDate: 'Set target date to {{date}}', cancel: 'Cancel'},
  attention: {needs_attention: 'Needs attention', blocked: 'Blocked', working: 'In progress', done_unread: 'Done, unread', settled: 'No action pending', unknown: 'Status unconfirmed'},
  progress: {
    deviceUnreachable: 'The machine cannot be reached. Waiting to reconnect.',
    dispatchedWaiting: 'Dispatched. Waiting for the device to report progress.',
  },
  task: {queued: 'Queued', pending: 'Pending', running: 'Running', starting: 'Starting', awaiting_approval: 'Awaiting approval', unknown: 'Unknown', cancel_requested: 'Cancelling', succeeded: 'Succeeded', failed: 'Failed', cancelled: 'Cancelled', blocked: 'Blocked'},
  exchange: {pending: 'Awaiting reply', responded: 'Replied', failed: 'Failed', cancelled: 'Cancelled'},
  capability: {model: 'Chat model', executor: 'Executor', device: 'Device', web_search: 'Web search', semantic_gate: 'Semantic check'},
  capabilityState: {ready: 'Ready', discoveredNotVerified: 'discovered, not verified', unconfigured: 'Not configured', blocked: 'Blocked', unknown: 'Unknown'},
  capabilityAction: {
    restart_coordinator: 'Managed config changed outside the service; restart the coordinator to load the latest config.',
    configure_model: 'Set the endpoint and model name under Settings → Model (keys never pass through chat or the model).',
    reconfigure_model: 'The model is unusable on the current runtime path (credentials unresolved, or invalid endpoint/generation params). Reconfigure under Settings → Model.',
    pair_device: 'Generate a pairing code under Pair device, then run the connector on the target host.',
    bring_device_online: 'All paired devices are offline; start the connector on a device host.',
    set_coordinator_env: 'Save {{var}} from the status bar. The browser encrypts it into the coordinator credential store; the value never enters chat. It applies to this process immediately and is loaded again on the next start. A value set only in the parent process environment still needs a restart. See RUNBOOK.',
    set_deployment_level: 'Start with --deployment-level L0, or set PANGPANG_DEPLOYMENT_LEVEL=L0 in.env.local (L0 is the personal-use tier — see SECURITY.md).',
    connect_executor: 'Connect or check an executor; review the per-item reasons, then re-probe.',
    pair_remote_executor: 'This coordinator is control-only and runs no local executor; pair a separate device as the executor.',
    enable_executor: 'The executor is disabled; re-enable it in config, then re-probe.',
    adjust_executor_policy: 'This bot is not in the executor’s allowed_bots; adjust the executor policy or reassign.',
    generic: 'Action needed; see the docs.',
  },
  work: {phase: {new: 'Just started', delivered: 'Delivered'}, checkpoint: {phase: 'Current phase', summary: 'Progress', completed: 'Completed', next_actions: 'Next', blocked_on: 'Waiting / Blocked'}},
  format: {sizeUnknown: 'Size unknown', empty: '—', daily: 'Daily at {{time}}', weekly: 'Weekly {{weekdays}} {{time}}', interval: 'Every {{minutes}} min', oneShot: 'Once · {{at}}', noTimezone: 'No timezone'},
  errors: {
    invalid_new_work: 'Choose either a new work item or a continuation in a private chat.',
    turn_budget: 'This turn reached its limit. Check progress before continuing.',
    work_calendar_expired: 'This work snapshot expired. Choose Reload to read current records.',
    routine_time_in_past: 'The scheduled time has passed. Choose a future time.',
    invalid_routine_title: 'Enter a schedule title of up to 100 characters.',
    invalid_response: 'The server returned incomplete or inconsistent data.',
    update_check_interrupted: 'The update check was interrupted. Check the server connection.',
    cloud_upgrade_target_changed: 'The cloud version changed. Refresh and confirm the upgrade again.',
    device_upgrade_in_progress: 'A device upgrade is in progress. Check the results shortly.',
    operation_failed: 'Operation failed.',
    file_action_rejected: "This computer's client does not support this file operation. Upgrade the connector and retry.",
    local_file_receive_disabled: 'This computer is not allowed to receive files. Open My computers and turn on Allow file receive for that device, then retry.',
    file_receive_connector_only: 'Only a paired remote computer can set file receive. This computer does not use that switch.',
    invalid_allow_file_receive: 'File receive can only be turned on or off.',
    allow_file_receive_required: 'Say whether file receive is allowed.',
    device_action_rejected: 'The connector on this computer does not support this operation. Upgrade the connector on that device first.',
    upload_too_large: 'Each file is at most 8MB.',
    connector_offline: 'This computer is currently offline.',
    routine_coalesced: 'This routine still has unfinished supervision or a pending task, so this run did not start.',
    connector_operation_pending: 'The computer timed out. Please retry shortly.',
    runner_rejected_request: 'The computer rejected the operation: the path is outside the authorized directory, is not a directory, or the file already exists.',
    transport_unavailable: 'Cannot reach this computer.',
    workspace_overlaps_control_plane: "The authorized directory overlaps PangPang's control directory and was rejected.",
    host_not_found: 'Computer not found.',
    host_no_workspace: 'This device has no executor working directory configured; cannot browse.',
    invalid_upload: 'Invalid file content.',
    invalid_max_concurrency: 'Concurrency must be 1–16.',
    invalid_service_bot_max_active_turns: 'Service Bot turn cap must be 1–16.',
    invalid_timeout: 'Timeout must be 30–86400 seconds.',
    invalid_priority: 'Priority must be 1–999, or left blank.',
    installation_busy: 'The executor is still working. Wait for the current task to finish before changing it.',
    installation_config_changed: 'The configuration was updated by another request. Please retry.',
    setup_scope_pending: 'This executor already has a pending setup of a different scope on this computer. Handle that card first. This click did not register it.',
    setup_request_expired_or_used: 'This confirmation has expired, so those settings were not applied. Deny it to close the card. You can request the same setup again.',
    setup_request_already_resolved: 'This confirmation was already handled. The page will update to the current result and will not apply it again.',
    cli_not_installed: 'The program to start is not installed on this computer. Install it, or choose an executor that is already installed, then approve again.',
    cwd_outside_allowed_roots: 'The working directory is outside the authorized range or inaccessible.',
    invalid_timeout_s: 'Timeout must be 30–86400 seconds.',
    empty_host_limits: 'Provide max_concurrency and/or timeout_s.',
    unsupported_host_field: 'Unsupported host limits field.',
    invalid_use_when: 'The purpose note cannot exceed 500 characters.',
    installation_not_found: 'This executor was not found.',
    invalid_cwd: 'Invalid working directory. Check the path and authorized range.',
    model_response_truncated: 'The model reply exceeded the output cap (output_tokens) and was truncated; this round stopped. Raise the output cap in "Global chat model settings", then send a message to continue.',
    model_endpoint_and_name_required: 'Enter both the model endpoint and the model name.',
    choose_key_or_no_auth: 'Paste an API key, or check "no auth".',
    endpoint_requires_https_or_loopback: 'The model endpoint must be https or a loopback address (http://127.0.0.1).',
    new_endpoint_requires_credential_choice: 'For a new endpoint, choose explicitly: paste an API key, or confirm no auth.',
    model_endpoint_requires_https_or_loopback: 'The model endpoint must be https or a loopback address (http://127.0.0.1).',
    model_endpoint_must_not_contain_credentials: 'The endpoint must not contain credentials; paste the API key in the field below.',
    model_credential_missing: 'This model needs an API key, but it was not found. Please re-enter it.',
    model_tool_call_unverified: 'The model failed the tool-call probe: it may not support function calling. Try another model or check the protocol settings.',
    model_tool_arguments_unverified: 'The model returned unparseable tool-call arguments; this protocol/model combination is not supported. Check the protocol or try another model.',
    model_vision_unverified: 'The model failed the vision probe: it may not accept image input. Turn off "supports images" and retry.',
    model_request_failed: 'Model request failed. Check the endpoint, model name and network.',
    model_rate_limited: 'Model rate-limited (429/quota). Retry later or check your quota.',
    model_timeout: 'The model timed out. Retry later or check whether the endpoint is reachable.',
    model_auth_failed: 'Authentication failed (401/403): the API key may be wrong or expired; a subscription login credential usually cannot be used directly as an API key; use a key issued by the API service. Verify and retry.',
    turn_retry_stale: 'This request has changed. Close the dialog and check its current status.',
    turn_retry_unsafe: 'This request has execution history or cannot be safely retried. Check the work and its results first.',
    turn_retry_work_closed: 'This work has ended. Its old request cannot be retried.',
    turn_retry_room_unsupported: 'In-place retry is not supported in meeting rooms. Correct the model configuration and check the room history and execution results before deciding whether to send a new instruction.',
    turn_retry_busy: 'This work still has pending or unconfirmed execution. Check its results first.',
    turn_retry_confirmation_required: 'Review and confirm the retry conditions for this request first.',
    turn_not_blocked: 'This request is no longer blocked. Check its current progress.',
    coordinator_env_not_allowlisted: 'That name cannot be saved here. Only the coordinator keys listed in the status bar are accepted.',
    sealed_credential_required: 'The key has to be encrypted in the browser before it is saved.',
    sealed_credential_rejected: 'The encrypted key could not be opened. Enter it again.',
    invalid_coordinator_env: 'That key was rejected. Use a single-line value.',

    invalid_output_tokens: 'Invalid output cap. Unknown models need at least 4096; lower than that truncates tool calls.',

    output_exceeds_context_window: 'The output cap does not fit in the context window (the prompt still needs room). On a 32K window, set the cap the model actually accepts, for example 8192.',

    invalid_context_window: 'Invalid context window. Use an integer of at least 5120, and not above the catalog window for this model.',
    executor_cleanup_unsupported: 'This device’s supervision tier does not allow this run (reliable stopping is not confirmed). Fix steps are on the task card below.',
    install_not_git_checkout: 'This installation is not confirmed to be a git checkout that supports online upgrade.',
    upgrade_blocked_active_runs: 'The device still has a run in progress, so the upgrade was blocked. Wait for it to finish and retry.',
    git_fetch_failed: 'Failed to fetch git updates.',
    git_fetch_timeout: 'Fetching git updates timed out after 120 seconds. Check access to the git remote and try again.',
    device_upgrade_failed: 'An internal error interrupted the upgrade. Check the coordinator logs.',
    cloud_upgrade_preflight_failed: 'An internal error interrupted cloud upgrade preflight. Check the coordinator logs.',
    target_commit_unavailable: 'The target commit does not exist on this device, so it cannot be upgraded.',
    target_commit_not_on_tracking_ref: 'The target commit is not on the device’s upgrade tracking ref; the upgrade was rejected.',
    cloud_upgrade_target_not_on_tracking: 'The cloud is running a commit that is not on its upgrade tracking ref (origin/main), so devices cannot obtain it. The upgrade was not queued.',
    git_reset_failed: 'The device failed to reset to the target commit.',
    bot_proposal_changed_since_review: 'This persona changed, so the version you were looking at was not written. Approve the version shown now.',
    bot_proposal_not_pending: 'This persona proposal was already handled.',
    dream_rollback_unavailable: 'There is no previous generation to restore.',
    dream_rollback_busy: 'Dreaming is still in progress, so the current memory was not moved.',
    dream_rollback_conflict: 'The current memory changed, so this rollback did not run.',

  },

  workpane: {
    pastProjects: 'Completed and archived',
    artifactTooLarge: '{{name}} was not collected. Its size of {{size}} bytes exceeds the 8 MiB limit.',
    snapshotFailed: 'A file could not be archived and was excluded from delivered attachments.',
    reviewAction: 'Review details', confirmAction: 'Confirm submission', submittingAction: 'Submitting…', editAction: 'Edit details',
    actionUnconfirmed: 'Outcome unconfirmed. Check the task or target file before trying again.',
    awaitingReceipt: 'Review submitted. The workspace remains isolated until a device receipt arrives.',
    hostRevoked: 'Device revoked. Its receipts can no longer be accepted.', hostOffline: 'Device offline. Execution is unverified.',
    receiptMissing: 'No verifiable completion receipt.', launchUncertain: 'Executor start could not be confirmed.',
    overDeadline: 'Deadline exceeded. The process may still be running.', evidenceMissing: 'Insufficient evidence to confirm the outcome.',
    noCopyTarget: 'No other host can receive files. Check connectivity and file receiving permissions.',
    invalidCopyPath: 'Enter an absolute file path on the target host without . or .. segments.',
    copyReview: 'Copy to the new path below? Existing files will not be overwritten.',
    reviewAndApprove: 'Review and approve',


    prevPage: 'Prev', nextPage: 'Next',

    pagerInfo: 'Page {{page}} / {{pages}} · {{total}} loaded',

    artifactPageInfo: 'Page {{page}}', loading: 'Loading…',

    projectsOverview: 'Projects', projectNamePrompt: 'Project name', createProjectFailed: 'Failed to create project',

    newProject: 'New project', noProjects: 'No projects yet.',

    projectWorkCount: 'Work items loaded: {{n}}', projectAttentionCount: 'Loaded items needing attention: {{n}}',
    pickMembers: 'Select at least one member', lead: 'Lead', createProject: 'Create project',
    membersRequired: 'Select at least one partner.', projectGoal: 'Project goal', enterRoom: 'Enter room',
    dreamFailed: 'Dreaming did not finish. The next scheduled time continues from the same place.',
    dreamNeedsApproval: 'Dreaming is waiting for approval of this executor.',
    dreamPublished: 'Dream memory was published. It is still a background reference, not an instruction.',
    dreamMarkRead: 'Mark read',
    dreamRollback: 'Restore the previous generation',
    dreamRolledBack: 'Current memory now points at the previous generation.',

    routines: 'Routines', noRoutines: 'No routines yet.', worksInProgress: 'Works in progress',

    viewDetail: 'View details', openBot: 'Open bot', continueWork: 'Continue this work',

    tabList: 'Now', tabCalendar: 'Calendar', tabHistory: 'Full history',
    listEmpty: 'No pending work, active work, or recent deliverables.',
    listIncompleteEmpty: 'Nothing in the current snapshot window. Older records may still exist, so this is not all clear.',
    listIncomplete: 'This snapshot window does not include every record.',
    listMore: 'Show more', listContinue: 'Continue loading',
    executionTasks: 'Tasks', noUnknownTasks: 'No unknown executions awaiting review.', statusUnknown: 'Unknown status',

    unknownTaskNote: 'Unclear whether it ran; will not auto-retry.',

    workspaceIsolated: 'The working directory is isolated; later tasks in the same directory will queue.',

    claimPending: 'Model resource awaiting review', claimNote: 'Can only be released after confirming the server-side request has ended.',

    submitAndRelease: 'Submit review and release',

    claimEvidencePrompt: 'Describe the review process and result (at least 10 characters). Submit only after confirming server-side inference has ended.',

    claimConfirm: 'Release the resource after confirming that inference has stopped?',

    artifacts: 'Deliverables & files', referenceInChat: 'Reference in chat', copyToHost: 'Copy to another host',

    targetHostPrompt: 'Target host ID', targetPathPrompt: 'Target absolute path (must be a new file)',

    snapshotNote: 'Tasks and works come from a bounded snapshot; artifacts use server-side keyset pagination so you can browse history beyond the snapshot window.',

    workDetail: 'Work details', fullRequirement: 'Full requirement', none: '(none)',

    botMessages: 'Bot messages (read-only)', exchangeDetails: 'Exchange details', close: 'Close',

    viewTaskAndLogs: 'View task and logs',

    workspaceIsolatedFull: 'The working directory is isolated; later tasks in the same directory will queue, and it can only be released after the execution boundary is verified.',

    approveExecution: 'Approve this execution', cancel: 'Cancel', reconcile: 'Reconcile result', retry: 'Retry',

    authorityGranted: 'Write access: pre-authorized (executor write tasks are queued automatically)',

    authorityNotGranted: 'Write access: approval required for each executor write task',

    pendingApproval: 'Awaiting approval', pendingTrigger: 'Awaiting trigger', triggered: 'Triggered', paused: 'Paused',

    nextRun: 'Next: ', lastRun: 'Last: ', derivedWork: 'Derived work: {{n}} loaded ',

    requiredHost: 'Required host: ', requiredInstallation: 'Required executor: ',

    pendingApprovalNote: 'Awaiting approval: enable after confirming the instruction, schedule, and authority. Write access is off by default: Executor write tasks will wait for per-task approval.',

    botRole: 'Bot role: ', botInstructions: 'Bot standing instructions: ',

    botProposals: 'Bots awaiting approval', botProposalCreate: 'Create. It appears only after approval.',

    botProposalUpdate: 'Persona edit. It is written only after approval.', botProposalArchive: 'Archive. The bot stays active until approval.',

    botModel: 'Model: ', approveBotVersion: 'Approve this version',

    botProposalTargetId: 'Existing bot id: {{id}}',

    botProposalNewName: 'Name that will be written: {{name}}',

    botProposalNote: 'This is the current version awaiting approval. Existing bots stay as they are until you approve it.',

    botProposalReplaceNote: 'Approving replaces the whole current persona of this bot, including later edits made in the panel.',

    grantWriteLabel: 'Pre-authorize writes for this routine (skip per-task approval)',

    approveAndEnable: 'Approve and enable', runNow: 'Run now', pause: 'Pause', resume: 'Resume', actionFailed: 'Operation failed',

    confirmNeverStarted: 'Confirm never started', confirmStopped: 'Confirm stopped',

    operatorResolveNoteLabel: 'Audit record: an operator-written human statement. The system did not verify this text.',

    recoveryEvidencePrompt: '{{label}} At least 10 characters.',

    recoveryConfirmNeverStarted: 'Release the working directory after confirming that the task never started?',

    recoveryConfirmStopped: 'Release the working directory after confirming that the executor process has stopped?',

    activityQueued: 'queued at {{time}}',

    activityStarting: 'starting at {{time}}',

    activityRunning: 'started at {{time}}',

    activityLastLog: 'last log {{time}}',

    activityRecent: 'latest step {{step}}',

    activityPresent: 'present {{files}}',

    activityUndeclared: 'no required files declared',

    activityCapped: 'log may have reached its cap',

    activityNone: 'no observable activity yet',
    supervisionWhy: 'This run was refused: the device’s supervision tier does not allow it, and child processes could not be reliably stopped.',
    supervisionLevelHint: 'This device’s execution level is {{level}}, which only allows strong supervision (Windows Job Object).',
    supervisionEnableL0: 'Set this device to L0 (affects this device only)',
    supervisionConsentHint: 'If the level is already L0 and it is still refused, the device has not recorded process-group consent (macOS / cgroup-less Linux). On that device: stop the connector, run the command below interactively and confirm the current risk version (the cloud cannot record it for you), then restart the connector:',
    supervisionThenRetry: 'When done, press "Retry".',
    copy: 'Copy', copied: 'Copied',

  },

  setup: {

    modelDialogTitle: "PangPang's global chat model",

    recentModels: 'Recent primary models',
    pickRecent: 'Load a previous configuration',
    forgetRecent: 'Forget',
    recentHint: 'The last 10 configurations exclude keys. For a different endpoint, enter a key or choose no authentication. Switching requires validation.',
    historyLoadFailed: 'Could not load recent models.',
    modelDialogDesc: 'The supervisor and all sub-bots share this endpoint. Tool-calling is verified before saving.',

    modelCatalogLoadFailed: 'Failed to load the model catalog. Use a custom endpoint or reopen settings.',

    validatingToolCalls: 'Verifying tool calls and result continuation…', saveFailed: 'Save failed',

    provider: 'Model provider', providerCustom: 'Custom / local / third-party compatible service', modelName: 'Model name',

    apiProtocol: 'API protocol', protocolOpenaiCompletions: 'OpenAI Chat Completions (for most compatible services)',

    apiBaseUrl: 'API base URL', outputCap: 'Output cap (tokens)',

    contextWindow: 'Context window (tokens)',

    outputCapHint: 'Max tokens generated per reply, minimum {{min}}. Too low truncates tool calls. A 32K window cannot use 32768; set the cap the model accepts and leave room for the prompt.',

    concurrency: 'Simultaneous model conversations',

    concurrencyRestart: 'Concurrency is saved. Restart the coordinator before it runs at the new limit.',

    serviceConcurrency: 'Service Bot simultaneous turns',

    serviceConcurrencyHint: 'How many work items a service bot can handle at once. Each item runs one turn at a time. Restart the coordinator to apply a saved change.',

    serviceConcurrencyRestart: 'Service Bot turn cap is saved. Restart the coordinator before it runs at the new limit.',

    statusBar: 'Status',

    optionalGate: 'Optional; chat does not depend on it',

    reasoningLevel: 'Reasoning effort', reasoningDefault: 'Server default (no forced toggle)', reasoningOff: 'Off / lowest level the model allows',

    advancedSettings: 'Advanced settings for compatible services',

    advancedHint: "Follow your provider's documentation. A model named Qwen may still use different API parameters; Default sends no thinking parameter.",

    thinkingFormat: 'Thinking param format', thinkingFormatAuto: 'Pi default adapter', budgetField: 'Thinking budget field',

    budgetFieldNone: "Don't override", thinkingBudget: 'Thinking token budget', tokenField: 'Output cap field',

    keepLegacy: 'Keep legacy generation params (only when model and endpoint are unchanged and no reasoning effort is set)',

    endpointHint: 'A custom URL must match the protocol: Anthropic usually takes the root URL, OpenAI usually includes /v1, Gemini usually includes /v1beta.',

    apiKey: 'API key', noAuth: 'This endpoint needs no authentication', vision: 'Model can see images (an image is used to verify on save)',

    keyStorageHint: 'The key is stored in the cloud encrypted credential store and never enters chat.',

    revokeConfirm: 'Delete the saved model API key? Later requests will block until it is set again.',

    keyRevoked: 'Key deleted. Later requests will block until it is set again; requests already sent may still be in progress.',
    visionDisabled: 'Image test failed: the model was saved, but vision is disabled. Re-enable it once the endpoint accepts images.',

    revokeFailed: 'Delete failed', revokeKey: 'Delete saved key', cancel: 'Cancel', validateAndSave: 'Validate and save',

    connectModelTitle: 'First connect a chat model for PangPang', connectModelDesc: 'Set it up once; shared by the supervisor and sub-bots.',

    setupModel: 'Set up model', needsSecretTitle: 'Secure key entry needed', configuringTitle: 'Device is applying setup',

    confirmSetupTitle: 'Confirm device setup', requestActionLine: 'Action: {{action}} · Agent: {{agent}}',

    actionConnectCli: 'Connect CLI', actionRemoveKey: 'Remove managed key', actionExecutorConfig: 'Change executor settings', cwdLine: 'Working directory: {{cwd}}',

    cwdDefault: "The device's authorized default directory", authLine: 'Auth: {{auth}}', authApiKey: 'Dedicated API-key window',

    authExisting: 'Existing CLI login', authUnregistered: 'Not registered', sharedQwen: "Shared Qwen: uses the device's registered resource policy",

    securityBoundary: "Only you can approve the API URL. Bots and file contents cannot choose where your key is sent.",

    apiEndpointOptional: 'API URL (leave blank to use the CLI default endpoint)', operationFailed: 'Operation failed',
    cardRetry: 'This did not finish. Try again. If it still fails, refresh the page and handle this card again.',

    applySettings: 'Apply these settings', denySettings: 'Deny', cannotOpen: 'Cannot open', openSecretWindow: 'Open key window',
    declareAdapterLine: 'Declare custom adapter: {{adapter}}',
    declareAdapterBoundary: 'Approving stores this exact row. The command is stored as shown.',
    commandLine: 'Command: {{command}}',
    rowProfile: 'Profile: {{profile}}',
    rowConcurrency: 'Concurrency: {{n}}',
    rowPriority: 'Priority: {{n}}',
    rowUseWhen: 'Use when: {{text}}',
    rowExtraArgv: 'Extra arguments: {{argv}}',
    rowStdin: 'Stdin: {{protocol}}',
    rowTimeout: 'Timeout (seconds): {{n}}',
    rowEnabled: 'Enabled',
    rowDisabled: 'Disabled',
    rowEnvLine: 'Environment: {{name}}={{value}}',
    rowEnvClear: 'Existing environment variables will be removed',
    rowSecretLine: 'Credential reference: {{name}} → {{id}}',
    rowSecretsClear: 'Existing credential references will be removed',
    rowExtraArgvClear: 'Existing extra arguments will be removed',
    rowSecretEnv: 'Secret variable: {{name}}',

    secretDialogTitle: 'Secure key entry', secretSaveHeading: 'Securely save the API key', cliDefaultEndpoint: 'CLI default endpoint',

    secret: 'Key', secretStorageHint: 'The browser encrypts it, then the target device decrypts and stores it. The key never enters chat or the model.',

    encryptAndSave: 'Encrypt and save',

    coordinatorEnvTitle: 'Coordinator keys',
    coordinatorEnvHint: 'The browser encrypts the value for this coordinator. It is stored in the credential vault and applied to this process. It never enters chat. A saved value is loaded again on the next start and replaces an inherited value for that name. A value set only in the parent environment still needs a restart.',
    coordinatorEnvSet: 'Saved',
    coordinatorEnvProcess: 'In this process',
    coordinatorEnvMissing: 'Not set',
    saveCoordinatorEnv: 'Save key',
    updateCoordinatorEnv: 'Update key',
    clearCoordinatorEnv: 'Remove saved key',
    clearCoordinatorEnvConfirm: 'Remove the saved {{var}} from the credential store? This process drops it when it matches the saved value. A parent-environment value returns on the next start.',
    coordinatorEnvDialogTitle: 'Save coordinator key',
    coordinatorEnvPurpose: 'Save {{var}} for this coordinator. The value is encrypted in the browser and does not enter chat.',
    coordinatorEnvStorageHint: 'Stored encrypted in this coordinator’s credential vault and applied to this process. Loaded again on the next start.',

  },

  filePreview: {title: 'File preview', close: 'Close file preview', type: 'Type', size: 'Size', host: 'Host', unknown: 'Not registered', copied: 'File copied', downloadView: 'A safe preview is unavailable. Download this file to view it.'},
  hosts: {
    executorReady: 'Ready', executorDiscovered: 'Discovered, not verified', executorUnavailable: 'Unavailable',


    connectWorkspace: 'Connect your workspace',

    connectWorkspaceDesc: 'After pairing, executors that this computer last reported and that are not registered yet are listed below. Register this executor submits that registration: the computer’s default working directory, its existing credential mode, and no new API address. A custom directory, a key, or an API address is still confirmed separately. This registration does not authorize task runs.',

    noModelSet: 'No model set', endpointConfigured: 'Endpoint configured', endpointUnconfigured: 'Endpoint not configured',

    setGlobalModel: 'Set global chat model', connectNewComputer: 'Connect new computer', myComputers: 'My computers',

    deviceRevoked: 'Device revoked', online: '● Online', offline: '○ Offline / awaiting connection', localDevice: '● Local',

    osUnregistered: 'OS not registered', asOf: 'as of {{time}}',

    revokeConfirm: "Revoke this device's cloud access? Running tasks will not be force-stopped.", revokeFailed: 'Revoke failed',

    revokeDevice: 'Revoke device access', probed: 'Detected · {{version}}', versionUnregistered: 'Version not registered',
    discoveredNotVerified: 'discovered, not verified · {{version}}', readyVerified: 'Ready · {{version}}',

    unavailable: 'Unavailable · {{reason}}', notProbed: 'Not checked', probeInstall: 'Check installation',

    noExecutors: 'No executors registered yet', pairDialogTitle: 'Connect a computer',
    unregisteredExecutors: 'Detected, not registered', registerExecutor: 'Register this executor', registerPending: 'Registration pending approval',
    registerScope: 'Registering {{adapter}} uses the default working directory on “{{host}}” and the executor’s existing credential mode. The version above is the last one the device reported; this click does not check that it still matches, and it does not prove the program is logged in. It does not authorize task runs. Not clicking does not register it.',
    registerStarted: 'Registration submitted. It appears in the executor list after the device reports back. It still cannot run tasks until you approve the first run.',
    registerAlready: 'This executor is already registered.',
    scanLocal: 'Scan this computer',
    scanLocalHint: 'Looks up built-in commands on this computer. Nothing is run, trusted, or registered until you submit it and approve the card.',
    hashVerified: 'Pinned hash matched',
    hashUnverified: 'No hash pin; hash was not checked',
    binaryChanged: 'The resolved program changed',
    scanRejected: 'Not registerable: {{reason}}',
    scanStage: 'Submit for approval',
    scanStaged: 'Submitted. Approve the card before this command is registered.',
    registerWorking: 'Registering on this computer',

    pairDialogDesc: 'Start the connector on that computer and fill in the cloud URL, allowed working directories, and the pairing code below.',

    pairCodeHint: 'The pairing code is valid for ten minutes and for one device only.', close: 'Close', unsavedChanges: 'Unsaved changes',

    invalidConcurrency: 'Concurrency must be 1–16.', invalidTimeout: 'Timeout must be 30–86400 seconds.',

    invalidPriority: 'Priority must be 1–999, or left blank.', invalidUseWhen: 'The purpose note cannot exceed 500 characters.',

    noChanges: 'No changes to the configuration; nothing to save.', saving: 'Saving…', configSaved: 'Configuration saved',

    saveFailedPrefix: 'Save failed: ', configureExecutor: 'Configure executor', concurrency: 'Concurrency',

    timeoutSeconds: 'Timeout (seconds)', priority: 'Priority', priorityPlaceholder: 'Default', enabled: 'Enabled',

    workingDir: 'Working directory', useWhen: 'When to use', saveConfig: 'Save config',
    executionLevel: 'Execution level',
    cloudServer: 'Cloud server',
    installVersion: 'Version {{version}} · {{hash}}',
    installVersionUnknown: 'Version unknown',
    versionHashUnknown: 'hash unknown',
    versionMismatch: 'Differs from cloud',
    upgradeTitle: 'Version & updates',
    checkUpdates: 'Check for updates',
    checkingUpdate: 'Checking for updates…',
    cloudAvailable: 'Update {{sha}} is available. Installing it restarts the cloud server.',
    cloudApplying: 'Updating the cloud server. Please wait…',
    cloudRestart: 'Waiting for the cloud server to restart and report {{sha}}…',
    cloudVerified: 'Update complete. The server restarted on {{sha}}. Reload the page to use the new interface.',
    cloudUnconfirmed: 'Restart not confirmed. Reload to check the service and version before trying again.',
    cloudPackage: 'This packaged installation cannot update online. Update the server through its original installation channel.',
    cloudUnknown: 'The server installation source is unknown. Refresh or check the installation on the host.',
    cloudCheckHint: 'Checking does not change the cloud server or connected devices.',
    cloudLatest: 'Already up to date.',
    cloudError: 'Could not complete the operation. {{reason}} Check and retry.',
    deviceAlign: 'Devices update to the current cloud version. Confirm cloud updates separately.',
    devicePending: 'A device is updating. Wait for its result.',
    deviceNoCandidates: 'No eligible online devices. Devices already on this version need no update.',
    upgradeCloud: 'Upgrade cloud',
    upgradeDevice: 'Upgrade this device',
    upgradeAllDevices: 'Upgrade all devices',
    upgradingDevices: 'Upgrading devices…',
    upgradeNone: 'No devices need an upgrade',
    batchCloudPreflight: 'Cloud preflight failed; no upgrade was sent',
    upgradeConfirmAll: 'Upgrade these devices to the current cloud version?\n{{names}}\nTarget commit: {{sha}}',
    batchResult: {updated: 'Updated / restarting', already_current: 'Already current', skipped: 'Skipped', blocked: 'Blocked by active tasks', unconfirmed: 'Unconfirmed; check again later', failed: 'Upgrade failed'},
    upgradePlanFailed: 'Could not check for updates',
    upgradeConfirmCloud: 'This will restart the cloud server and overwrite uncommitted code changes in its checkout. Upgrade to this commit?\n{{sha}}',
    upgradeConfirmDevice: 'Upgrade "{{name}}" to the same commit as the cloud?\n{{sha}}',
    upgradeRestarting: 'Updated; restarting…',
    upgradeCurrent: 'Already on the target version',
    upgradeUnconfirmed: 'The upgrade result is not confirmed yet; refresh the device status',
    upgradePending: 'The upgrade result is not confirmed yet. The operation may still be running; refresh the device status later.',
    upgradeUnavailable: 'This install is not an upgradable git checkout',
    upgradeSourceUnknown: 'This installation is not confirmed to support online upgrade',
    upgradeNeedCommit: 'Cloud has not reported a valid commit yet',
    executionLevelHint: 'Affects this device only. L0 (personal use): allows the device-proven cooperative supervision tiers (on macOS or cgroup-less Linux the device must also record process-group consent). L1/L2: strong supervision (Windows Job Object) only.',
    hostLimitsTitle: 'Task limits',
    hostLimitsHint: 'How many tasks this computer may run at once, and the default time limit for each new task. Blank keeps the previous rule (executor default concurrency 1; timeout 3600s). Changing limits does not require re-approving grants.',
    hostConcurrencyPlaceholder: 'Default {{default}} (executor)',
    hostTimeoutPlaceholder: 'Default {{default}}s',
    saveHostLimits: 'Save task limits',
    hostLimitsSaved: 'Task limits saved',
    allowFileReceive: 'Allow file receive',
    allowFileReceiveHint: 'Allow this computer to receive files sent from elsewhere (for example chat images). Off by default; a missing setting counts as off. The connector applies the change immediately — no restart and no database edit. The computer must be online.',
    fileReceiveSaved: 'Allow file receive updated',
    fileReceivePending: 'This computer has not confirmed yet. The switch may apply shortly; refresh the device status.',
    dreamingTitle: 'Dreaming',
    dreamingHint: 'Once a day, the executor you pick rewrites each project’s memory from receipts, artifact records, and checkpoints already returned. A remote executor cannot be used yet, because its draft cannot be brought back. If the executor is busy or offline, the pass waits and does not interrupt a running task.',
    dreamingRemote: ' (remote, draft cannot be retrieved)',
    dreamingEnabled: 'Dreaming on',
    dreamingExecutor: 'Executor',
    dreamingExecutorNone: 'Choose one executor',
    dreamingTime: 'Time',
    dreamingTimezone: 'Asia/Shanghai',
    dreamingSave: 'Save dreaming',
    dreamingSaved: 'Dreaming settings saved',
    dreamingNeedExecutor: 'Choose one executor before turning dreaming on.',
    dreamingTimeInvalid: 'Time must be HH:MM.',

  },

  chat: {

    startTitle: 'Start a conversation', startHint: 'Describe your goal or attach a file.',
    botFallback: 'PangPang', executorFallback: 'executor', emptyTitle: 'Connect a working Agent first.',

    emptyHint: 'Only then can tasks be assigned automatically.', thinking: 'Thinking…',

    workingComplex: "This one's a bit involved — I'm on it, results shortly…",

    delegatedTo: 'Handed off to {{name}}: {{text}} — in progress…', dispatchedTo: 'Dispatched to {{executor}}: {{prompt}}, in progress…',

    awaitingResult: 'Waiting for the result…', awaitingApprovalLabel: 'Awaiting your approval', needsConfirm: '⏸ Needs your confirmation before running',
    pendingApprovalHint: '{{n}} waiting for your approval. Use the card below.',
    progressLastLog: 'last log {{time}}', progressStep: '{{tool}} {{path}}', progressTool: '{{tool}}', progressMore: ' ·+{{n}}',
    progressAwaitingTool: 'starting / waiting for the first tool',
    progressToolsNotVisible: 'running / tools temporarily not visible',

    executorPrefix: 'Executor {{id}}', approve: 'Approve', approveOnce: 'This time only', approveAlways: 'Always', cancel: 'Cancel', needsAttention: 'Needs attention',
    runDevice: 'Device {{name}}', runCommand: 'Command {{command}}', runCwd: 'Working directory {{cwd}}',
    runRoots: 'Allowed directories {{roots}}', runTruncated: 'Command or directories were truncated',
    runSupervision: 'Supervision {{supervision}} · process-group consent {{consent}}', runCredentials: 'Credentials {{ids}}',

    unknownTaskNote: 'Task {{id}} status is unknown; the working directory stays isolated. A stop request needs evidence the execution boundary has halted.',

    stopWork: 'Stop this work', operationFailed: 'Operation failed',

  },

  composer: {
    newWork: 'Start a new work item with this message',

    uploadingWait: 'Files are still uploading. Please wait before sending.', routeFallback: 'Routing is limited. Continuing the current work.',

    workSwitched: 'Switched to another work item.', sendFailed: 'Failed to send', noServer: 'Not connected to the main server yet',

    modelImageTooLarge: 'Uploaded {{size}} bytes. The image exceeds the 5 MiB model input limit and can still be sent as a file.',
    fileTooLarge: '{{name}} ({{size}} bytes) exceeds the 8 MiB upload limit', pastedImage: 'Pasted image',

    hint: 'Just say what you need; PangPang will link existing work and projects.', uploadFile: 'Upload file', referenceDeviceFile: 'Reference device file',

    uploadingSuffix: ' (uploading…)', removeFile: 'Remove {{name}}', continueTarget: 'Your next message will continue this work: {{goal}}',

    movePrevious: 'Also move the previous message into this Work',

    placeholder: 'Tell PangPang what you need—a new request, an update, or a change of direction… (Enter to send; Shift+Enter for a new line)', send: 'Send',

  },

  msg: {
    copyCode: 'Copy code', copyFailed: 'Copy failed. Select the text manually.',

    you: 'You', sentTo: 'Sent to {{name}}', from: 'Message from {{name}}', exchange: 'Exchange', leadTag: 'Lead',

    copy: 'Copy', reply: 'Reply',

    handoffDetails: 'Handoff details', resultEvidence: 'Result & evidence', botReportNotVerified: "Bot's own report, not independently verified",

    mode: { deliverToUser: 'Deliver to user', returnToSender: 'Return to sender' },

    exec: {
      line: '{{status}}: {{reason}}',
      missingOutputs: 'Missing outputs: {{names}}', late: '(late result; work progress unchanged)', truncated: '(showing the end only)',
      sideEffectsUnknown: 'Execution stopped, but whether earlier actions took effect is unknown. Check before retrying.',
      reason: {
        required_output_missing: 'Required output files are missing', declared_output_missing: 'Declared output files were not produced',
        queue_timeout: 'Timed out in the queue before starting', execution_vanished: 'The execution disappeared mid-run', execution_state_unknown: 'Execution state unknown',
        capability_hold: 'Held: the device lacks a required capability', recovery_poison_cap: 'Stopped retrying after repeated recovery failures', receipt_missing: 'No execution receipt was received',
        other: 'Reason: {{code}}',
      },
    },

    field: {

      targetBot: 'Handoff to', goal: 'Goal', request: 'Request', acceptance: 'Acceptance criteria', constraints: 'Constraints',

      facts: 'Known facts', completed: 'Completed', openQuestions: 'Open questions', mode: 'Delivery mode', summary: 'Result',

      result: 'Result', executionResult: 'Execution result', artifactRefs: 'Artifacts', outputs: 'Output files',

      evidenceRefs: 'Evidence', error: 'Error', verificationStatus: 'Verification status', sourceWork: 'Source work', other: 'Other',

    },

  },

  inspector: {

    currentWork: 'Current work', noActiveWork: 'No work in progress yet.', noGoal: '(no goal)', blockedReason: 'Blocked by: ',

    cancelling: 'Cancelling… (waiting for the execution boundary to confirm it stopped)', stopWork: 'Stop this work', needsApproval: '⏸ Needs your approval: {{prompt}}',
    pendingApprovalElsewhere: '{{n}} waiting for your approval. See the card at the bottom of the chat.',

    approve: 'Approve', cancel: 'Cancel', unknownStatus: 'Status unknown: {{installation}} · {{host}}. Resolve after verification.',

    reconcile: 'Reconcile result', operationFailed: 'Operation failed',

  },

  header: {

    workspaceReady: 'Workspace ready', channelIsolated: 'Execution channel isolated', globalWorking: '{{n}} in progress',

    globalBlocked: '{{n}} blocked', activityTitle: 'Whole-workspace status (not the current bot)', pending: 'Pending {{n}}',

    connecting: 'Connecting…', connectingDot: '● Connecting', connected: '● Connected', reconnecting: '◌ Reconnecting',

    refresh: 'Refresh', menu: 'Menu', defaultBotName: 'PangPang',

  },

  nav: {

    chat: 'Bots & Chat', work: 'Work', hosts: 'My Computers', brand: 'PangPang', partners: 'Long-term partners', projects: 'Projects',

    createBotTitle: 'Create a long-term bot', settingsTitle: 'Edit current bot', settings: 'Settings', busyTitle: 'Server: in progress',

    busy: 'In progress', connected: '● Connected', logout: 'Log out', editRole: 'Edit long-term role', createBot: 'Create long-term bot',

    fieldName: 'Name', fieldRole: 'Role', fieldInstructions: 'Long-term instructions', fieldModel: 'Model', globalModel: 'Global chat model',

    saveFailed: 'Failed to save', archiveConfirm: 'Archive this long-term bot? Existing history will not be deleted.', archiveFailed: 'Failed to archive',

    archiveBot: 'Archive bot', cancel: 'Cancel', save: 'Save',

  },

  file: {

    title: 'Reference a device file', deviceLabel: 'File location', mainServer: 'Main server', onlineDevice: 'Online device',

    workingDir: 'Working directory', up: '↑ Up', truncated: 'Showing first 500 items only.', emptyDir: '(empty folder)',

    loading: 'Loading…', hint: 'Only files inside the executor working directory are browsable; referencing does not modify the original.', selectedPrefix: 'Selected: ',

    pickPrompt: 'Pick a file from the working directory above.', cancel: 'Cancel', reference: 'Reference file',

  },

  attention2: {
    changed: 'This item has changed. Refresh to check its current status.',

    title: 'Pending',

    noGoal: '(no goal)', routinePending: 'Routine awaiting approval',

    botCreate: 'New bot awaiting approval', botUpdate: 'Bot persona awaiting approval', botArchive: 'Archive bot awaiting approval',

    botProposalTarget: 'Existing: {{name}}',

    more: '{{n}} more — see Work', empty: 'Nothing needs your attention.',

  },

  media: {

    zoom: 'Zoom image {{alt}}', preview: 'Image preview {{alt}}', closePreview: 'Close image preview', download: 'Download {{name}}',

    tooBig: 'File is large; download to view.', loadFailed: 'Preview failed to load; download to view.',

  },

  login: {
    verifyUpdate: 'Sign in again to verify that the cloud server restarted on the requested version.',

    failed: 'Login failed', headline: 'A place for every piece of work.', subtitle: 'One steward, a team of long-term bots, connected to all your computers.',

    accessKey: 'Access key', enter: 'Enter the studio →',

    keyHint: 'The key is shown once in the coordinator terminal on first start. To see it again, run pangpang cloud --show-access-key on that computer (an interactive terminal is required). The key is never written into chat.',

  },

  turnRetry: {
    actor: '{{name}} could not finish this request',
    retry: 'Retry this request',
    explain: 'After correcting the model configuration, retry the same request. Existing work, permissions and budgets are preserved.',
    confirm: 'Retry this request now?',
    unavailable: 'This request cannot be safely retried. Check the current work and any pending execution before sending a new instruction.',
  },
  facts: { createdAt: 'Created' },

} as const;
