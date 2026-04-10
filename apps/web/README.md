# Agent4ZK Web Frontend

Vue 3 web application for the Agent4ZK AI workspace, designed with a ChatGPT-inspired interface.

## Features

- **ChatGPT-style Interface**: Clean, modern UI with sidebar and chat area
- **Real-time Event Streaming**: SSE-based live updates from the backend
- **Session Management**: Create, switch, and delete chat sessions
- **File Upload**: Attach files to your messages
- **Approval Workflow**: Modal for approving sensitive operations
- **Dark Mode**: Full dark mode support
- **Responsive Design**: Works on desktop and mobile

## Tech Stack

- **Framework**: Vue 3 with Composition API
- **Language**: TypeScript
- **Build Tool**: Vite
- **Styling**: Tailwind CSS
- **State Management**: Pinia
- **Routing**: Vue Router
- **Icons**: Lucide Vue Next
- **Markdown**: markdown-it with syntax highlighting (highlight.js)

## Project Structure

```
src/
├── components/
│   ├── layout/
│   │   ├── AppLayout.vue        # Main layout wrapper
│   │   ├── ChatSidebar.vue      # Sidebar with session history
│   │   └── ChatArea.vue         # Main chat area
│   └── chat/
│       ├── ChatHeader.vue       # Chat header
│       ├── ChatMessages.vue     # Message display with markdown
│       ├── ChatInput.vue        # Text input area
│       ├── MessageActions.vue   # Message action menu
│       ├── UserAvatar.vue       # User avatar component
│       ├── AssistantAvatar.vue  # AI avatar component
│       └── ApprovalModal.vue    # Approval dialog
├── stores/
│   ├── session.ts               # Session management store
│   ├── chat.ts                  # Chat messages and streaming
│   └── app.ts                   # App-wide state
├── services/
│   └── api.ts                   # API client and types
├── views/
│   ├── ChatView.vue             # Main chat view
│   └── SettingsView.vue         # Settings page
├── router/
│   └── index.ts                 # Vue Router config
├── styles/
│   └── main.css                 # Global styles and Tailwind
├── App.vue                      # Root component
└── main.ts                      # Entry point
```

## Getting Started

### Installation

```bash
# Install dependencies
npm install
```

### Configuration

Create a `.env` file:

```bash
cp .env.example .env
```

Edit `.env` to set the API base URL:

```bash
VITE_API_BASE_URL=http://localhost:8000
```

### Development

```bash
npm run dev
```

The app will be available at `http://localhost:3000`

### Build

```bash
npm run build
```

### Preview

```bash
npm run preview
```

## Design System

The design follows ChatGPT's aesthetic with:

- **Colors**: Neutral palette with accent color (#10a37f)
- **Typography**: System fonts for clean, readable text
- **Spacing**: Consistent 4px-based spacing system
- **Shadows**: Subtle shadows for depth
- **Rounded corners**: Smooth rounded elements (8px-16px)
- **Transitions**: Smooth animations for interactions

## API Integration

The frontend communicates with the backend via REST API and Server-Sent Events (SSE):

- **Sessions**: `/v1/sessions`
- **Runs**: `/v1/runs`
- **Events**: `/v1/runs/{run_id}/events` (SSE)
- **Files**: `/v1/files`

See `src/services/api.ts` for the complete API client.

## Component Usage

### AppLayout

Main layout wrapper with sidebar and chat area.

```vue
<AppLayout />
```

### ChatInput

Message input with file attachment support.

```vue
<ChatInput
  :disabled="isStreaming"
  @send="handleSendMessage"
  @stop="handleStop"
/>
```

### ApprovalModal

Modal for approving sensitive operations.

```vue
<ApprovalModal
  :run-id="currentRunId"
  @approve="handleApprove"
  @close="modalOpen = false"
/>
```
