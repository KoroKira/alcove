import React, { useRef, useState, useEffect, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import MonacoEditor from '@monaco-editor/react';
import type * as Monaco from 'monaco-editor';
import type { NonDeleted, ExcalidrawEmbeddableElement } from '@atyrode/excalidraw/element/types';
import type { ExcalidrawImperativeAPI } from '@atyrode/excalidraw/types';
import { updateTooltipPosition, getTooltipDiv } from '@atyrode/excalidraw';
import SearchableLanguageSelector from './SearchableLanguageSelector';
import { useHtmlEditor, HtmlEditorControls, getDefaultHtml, HtmlEditorSplitView } from './HtmlEditor';
import './Editor.scss';
import { editorFontSize } from '../../lib/visualViewport';

const TopTooltip: React.FC<{label: string, children: React.ReactNode}> = ({ label, children }) => {
  const handlePointerEnter = (event: React.PointerEvent<HTMLDivElement>) => {
    const tooltip = getTooltipDiv();
    tooltip.classList.add("excalidraw-tooltip--visible");
    tooltip.textContent = label;
    
    const itemRect = event.currentTarget.getBoundingClientRect();
    updateTooltipPosition(tooltip, itemRect, "top");
  };
  
  const handlePointerLeave = () => {
    getTooltipDiv().classList.remove("excalidraw-tooltip--visible");
  };
  
  return (
    <div 
      className="excalidraw-tooltip-wrapper"
      onPointerEnter={handlePointerEnter}
      onPointerLeave={handlePointerLeave}
    >
      {children}
    </div>
  );
};

interface EditorProps {
  defaultValue?: string;
  language?: string;
  theme?: string;
  height?: string | number;
  options?: Monaco.editor.IStandaloneEditorConstructionOptions;
  onChange?: (value: string | undefined) => void;
  onMount?: (editor: Monaco.editor.IStandaloneCodeEditor) => void;
  onLanguageChange?: (language: string) => void; // Callback for language changes
  className?: string;
  showLanguageSelector?: boolean;
  element?: NonDeleted<ExcalidrawEmbeddableElement> | undefined;
  excalidrawAPI?: ExcalidrawImperativeAPI | undefined;
  autoSaveInterval?: number; // Interval in ms to auto-save content to customData
}

const Editor: React.FC<EditorProps> = ({
  defaultValue = '',
  language = 'plaintext',
  theme = 'vs-dark',
  height = '100%',
  options = {
    minimap: { enabled: false },
    scrollBeyondLastLine: false,
    fontSize: editorFontSize(12, typeof window === 'undefined' ? 1024 : window.innerWidth), // >=16px on phones (#117)
    automaticLayout: true
  },
  onChange,
  onMount,
  onLanguageChange,
  className = 'editor__container',
  showLanguageSelector = true,
  element,
  excalidrawAPI,
  autoSaveInterval = 2000 // Default to 2 seconds
}) => {
  const { t } = useTranslation();
  const editorRef = useRef<Monaco.editor.IStandaloneCodeEditor | null>(null);
  const monacoRef = useRef<typeof Monaco | null>(null);
  const [currentLanguage, setCurrentLanguage] = useState(
    element?.customData?.editorLanguage || language
  );
  const contentRef = useRef(defaultValue);
  const lastSavedContentRef = useRef('');
  const lastSavedLanguageRef = useRef(language);
  const elementIdRef = useRef(element?.id);
  const isInitialMountRef = useRef(true);

  // Special effect to handle initial mount and force language reload
  useEffect(() => {
    if (!editorRef.current) return;
    
    if (isInitialMountRef.current && element?.customData?.editorLanguage) {
      const model = editorRef.current.getModel();
      if (model) {
        monacoRef.current?.editor.setModelLanguage(model, element.customData.editorLanguage);
        
        setTimeout(() => {
          // This triggers Monaco to re-process the content with the correct language
          const currentValue = model.getValue();
          model.setValue(currentValue);
        }, 50);
      }
      
      isInitialMountRef.current = false;
    }
  }, [element?.customData?.editorLanguage]);

  // Update editor content when element changes (e.g., when cloned or pasted)
  useEffect(() => {
    if (!editorRef.current || !element) return;
    
    if (element.id !== elementIdRef.current) {
      elementIdRef.current = element.id;
      
      // First update language if needed - do this before setting content
      if (element.customData?.editorLanguage) {
        setCurrentLanguage(element.customData.editorLanguage);
        lastSavedLanguageRef.current = element.customData.editorLanguage;
        
        const model = editorRef.current.getModel();
        if (model) {
          monacoRef.current?.editor.setModelLanguage(model, element.customData.editorLanguage);
          
          if (element.customData?.editorContent) {
            model.setValue(element.customData.editorContent);
            contentRef.current = element.customData.editorContent;
            lastSavedContentRef.current = element.customData.editorContent;
            
            // Force a re-processing of the content with the new language after a short delay
            // This is crucial for fixing linting errors when pasting/cloning elements
            setTimeout(() => {
              const currentValue = model.getValue();
              model.setValue(currentValue);
            }, 50);
          }
        } else {
          if (element.customData?.editorContent) {
            editorRef.current.setValue(element.customData.editorContent);
            contentRef.current = element.customData.editorContent;
            lastSavedContentRef.current = element.customData.editorContent;
          }
        }
      } else if (element.customData?.editorContent) {
        editorRef.current.setValue(element.customData.editorContent);
        contentRef.current = element.customData.editorContent;
        lastSavedContentRef.current = element.customData.editorContent;
      }
    }
  }, [element, showLanguageSelector]);

  const handleEditorDidMount = (editor: Monaco.editor.IStandaloneCodeEditor, monaco: typeof Monaco) => {
    editorRef.current = editor;
    monacoRef.current = monaco;
    
    // First check and set the language before setting content
    // This ensures Monaco uses the correct language mode from the start
    if (element?.customData?.editorLanguage) {
      setCurrentLanguage(element.customData.editorLanguage);
      lastSavedLanguageRef.current = element.customData.editorLanguage;
      
      const model = editor.getModel();
      if (model) {
        monacoRef.current?.editor.setModelLanguage(model, element.customData.editorLanguage);
        
        if (element?.customData?.editorContent) {
          model.setValue(element.customData.editorContent);
          contentRef.current = element.customData.editorContent;
          lastSavedContentRef.current = element.customData.editorContent;
          
          setTimeout(() => {
            const currentValue = model.getValue();
            model.setValue(currentValue);
          }, 50);
        }
      } else {
        if (element?.customData?.editorContent) {
          editor.setValue(element.customData.editorContent);
          contentRef.current = element.customData.editorContent;
          lastSavedContentRef.current = element.customData.editorContent;
        }
      }
    } else if (element?.customData?.editorContent) {
      editor.setValue(element.customData.editorContent);
      contentRef.current = element.customData.editorContent;
      lastSavedContentRef.current = element.customData.editorContent;
    }
    
    if (onMount) {
      onMount(editor);
    }
  };

  const handleEditorChange = (value: string | undefined) => {
    if (value !== undefined) {
      contentRef.current = value;
    }
    if (onChange) {
      onChange(value);
    }
  };

  const saveContentToCustomData = useCallback(() => {
    if (!element || !excalidrawAPI || !editorRef.current) return;
    
    const content = editorRef.current.getValue();
    
    if (content === lastSavedContentRef.current && 
        currentLanguage === lastSavedLanguageRef.current) {
      return;
    }
    
    lastSavedContentRef.current = content;
    lastSavedLanguageRef.current = currentLanguage;
    
    const elements = excalidrawAPI.getSceneElementsIncludingDeleted();
    
    const updatedElements = elements.map((el: { id: string; customData?: Record<string, unknown> }) => {
      if (el.id === element.id) {
        const customData = {
          ...(el.customData || {}),
          editorContent: content,
          editorLanguage: currentLanguage
        };
        
        return { ...el, customData };
      }
      return el;
    });
    
    excalidrawAPI.updateScene({
      elements: updatedElements
    });
  }, [element, excalidrawAPI, currentLanguage]);

  useEffect(() => {
    if (!element || !excalidrawAPI) return;
    
    const intervalId = setInterval(saveContentToCustomData, autoSaveInterval);
    
    return () => {
      clearInterval(intervalId);
      saveContentToCustomData();
    };
  }, [element, excalidrawAPI, saveContentToCustomData, autoSaveInterval]);

  const handleLanguageChange = (newLanguage: string) => {
    setCurrentLanguage(newLanguage);
    
    if (editorRef.current) {
      const model = editorRef.current.getModel();
      if (model) {
        monacoRef.current?.editor.setModelLanguage(model, newLanguage);
        
        // Force a re-processing of the content with the new language
        // This is what fixes the linting errors when manually switching languages
        setTimeout(() => {
          const currentValue = model.getValue();
          model.setValue(currentValue);
        }, 10);
      }
    }
    
    if (onLanguageChange) {
      onLanguageChange(newLanguage);
    }
  };

  const formatDocument = () => {
    if (editorRef.current) {
      editorRef.current.getAction('editor.action.formatDocument')?.run();
    }
  };

  const isHtml = currentLanguage === 'html';
  
  // Always initialize HTML editor hooks, but pass isActive flag
  const htmlEditor = useHtmlEditor(
    element, 
    editorRef, 
    excalidrawAPI, 
    isHtml
  );
    
  const showSplitView = isHtml && !htmlEditor.createNew && htmlEditor.showPreview;

  return (
    <div className={`editor__wrapper ${showSplitView ? 'editor__wrapper--split' : ''}`}>
      <MonacoEditor
        height={height}
        language={currentLanguage}
        defaultValue={defaultValue || (isHtml ? getDefaultHtml() : '')}
        theme={theme}
        options={options}
        onMount={handleEditorDidMount}
        onChange={handleEditorChange}
        className={className}
      />
      
      {/* Render the HTML preview in split view mode */}
      {showSplitView && (
        <HtmlEditorSplitView
          editorContent={contentRef.current || ''}
          previewContent={htmlEditor.previewContent}
          showPreview={htmlEditor.showPreview}
        />
      )}
      {showLanguageSelector && (
        <div className="editor__toolbar">
          {/* Show HTML-specific controls when language is HTML */}
          {isHtml && (
            <div className="editor__html-controls">
              <HtmlEditorControls
                createNew={htmlEditor.createNew}
                setCreateNew={htmlEditor.setCreateNew}
                applyHtml={htmlEditor.applyHtml}
                showPreview={htmlEditor.showPreview}
                togglePreview={htmlEditor.togglePreview}
              />
            </div>
          )}
          
          {/* Group format button and language selector together on the right */}
          <div className="editor__toolbar-right">
            <TopTooltip label={t('editorUi.format')} children={
              <button 
                className="editor__format-button" 
                onClick={formatDocument}
                aria-label={t('editorUi.formatDocument')}
              >
                <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">
                  <path d="M2 4H14M4 8H12M6 12H10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
                </svg>
              </button>
            } />
            
            <SearchableLanguageSelector 
              value={currentLanguage} 
              onChange={handleLanguageChange}
              className="editor__language-selector"
            />
          </div>
        </div>
      )}
    </div>
  );
};

export default Editor;
