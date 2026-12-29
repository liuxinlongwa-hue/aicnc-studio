import React from 'react';
import { AlertTriangle, RotateCcw } from 'lucide-react';

interface ErrorBoundaryProps {
  children: React.ReactNode;
  scope?: string;
}

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string;
}

/**
 * 全局与 3D 视口崩溃防线：防止 Three.js CSG / 异常导入数据导致整页白屏。
 */
export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      errorMessage: error?.message || String(error || '未知渲染错误'),
    };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    console.error(`[AICNC ErrorBoundary:${this.props.scope || 'app'}]`, error, info.componentStack);
  }

  handleRecover = () => {
    this.setState({ hasError: false, errorMessage: '' });
  };

  render() {
    if (!this.state.hasError) return this.props.children;
    return (
      <div className="h-full w-full min-h-[260px] flex items-center justify-center bg-[#f1f5f9] p-6">
        <div className="max-w-md w-full rounded-xl border border-amber-200 bg-white shadow-sm p-5 space-y-3">
          <div className="flex items-center gap-2.5 text-amber-700">
            <AlertTriangle className="w-5 h-5 shrink-0" />
            <h2 className="text-sm font-semibold">
              {this.props.scope ? `${this.props.scope} 遇到异常` : '页面渲染遇到异常'}
            </h2>
          </div>
          <p className="text-xs text-slate-600 leading-relaxed">
            别担心，您的工程数据已自动暂存在本地浏览器中。您可以先尝试恢复视图，或刷新页面继续工作。
          </p>
          <details className="text-[11px] text-slate-500 bg-slate-50 border border-slate-200 rounded p-2">
            <summary className="cursor-pointer select-none font-medium text-slate-600">查看错误详情</summary>
            <pre className="mt-1.5 whitespace-pre-wrap break-all font-mono text-[10px] text-red-600">
              {this.state.errorMessage}
            </pre>
          </details>
          <div className="flex items-center gap-2 pt-1">
            <button
              type="button"
              onClick={this.handleRecover}
              className="h-8 px-3 rounded bg-blue-600 hover:bg-blue-700 text-white text-xs font-medium inline-flex items-center gap-1.5"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              尝试恢复
            </button>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="h-8 px-3 rounded border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium"
            >
              刷新页面
            </button>
          </div>
        </div>
      </div>
    );
  }
}
