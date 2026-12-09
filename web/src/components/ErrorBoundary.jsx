import { Component } from 'react';

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch() {
    // Error captured by boundary fallback UI without leaking internals
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="login-shell">
          <div className="login-card" style={{ textAlign: 'center' }}>
            <h2 style={{ fontSize: '1.15rem', fontWeight: 800 }}>Algo deu errado na interface</h2>
            <p className="text-muted" style={{ fontSize: 13.5 }}>
              Ocorreu um erro inesperado ao renderizar esta tela. Seus dados continuam seguros.
            </p>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => window.location.reload()}
            >
              Recarregar página
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
