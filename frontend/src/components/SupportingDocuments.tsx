import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Alert,
  Box,
  Chip,
  CircularProgress,
  IconButton,
  List,
  ListItem,
  ListItemIcon,
  ListItemText,
  Paper,
  Stack,
  Tooltip,
  Typography,
} from '@mui/material'
import UploadFileOutlinedIcon from '@mui/icons-material/UploadFileOutlined'
import PictureAsPdfOutlinedIcon from '@mui/icons-material/PictureAsPdfOutlined'
import DescriptionOutlinedIcon from '@mui/icons-material/DescriptionOutlined'
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline'
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline'
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline'
import { useAppState } from '../context/AppContext'
import { deleteDocument, getDocumentStatus, listDocuments, uploadDocument } from '../api/backend'
import type { DocumentSummary } from '../types'
import { normalizeError } from '../utils/errorMessage'

const ALLOWED_EXTENSIONS = ['.pdf', '.txt', '.md']
const MAX_FILE_SIZE = 20 * 1024 * 1024 // 20MB, mirrors the backend's document limit
const POLL_INTERVAL_MS = 3000

function validateFileClientSide(file: File): string | null {
  const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  if (!ALLOWED_EXTENSIONS.includes(ext)) {
    return `Unsupported file type "${ext || 'unknown'}". Upload a PDF, TXT, or Markdown file.`
  }
  if (file.size > MAX_FILE_SIZE) {
    const sizeMb = (file.size / (1024 * 1024)).toFixed(1)
    return `File is ${sizeMb} MB, which exceeds the 20 MB limit.`
  }
  return null
}

function docTypeIcon(docType: DocumentSummary['docType']) {
  if (docType === 'pdf') return <PictureAsPdfOutlinedIcon fontSize="small" />
  return <DescriptionOutlinedIcon fontSize="small" />
}

function StatusIndicator({ status }: { status: DocumentSummary['status'] }) {
  if (status === 'ready') {
    return (
      <Tooltip title="Ready">
        <CheckCircleOutlineIcon fontSize="small" color="success" />
      </Tooltip>
    )
  }
  if (status === 'failed') {
    return (
      <Tooltip title="Processing failed">
        <ErrorOutlineIcon fontSize="small" color="error" />
      </Tooltip>
    )
  }
  // pending / processing — the backend doesn't currently emit a distinct
  // "processing" status (chunking + embedding happen as one atomic step
  // straight from pending to ready/failed), so both render the same spinner.
  return (
    <Tooltip title="Processing…">
      <CircularProgress size={16} thickness={5} />
    </Tooltip>
  )
}

export default function SupportingDocuments() {
  const { state } = useAppState()
  const [documents, setDocuments] = useState<DocumentSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [uploading, setUploading] = useState(false)
  const [isDragging, setIsDragging] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const loadDocuments = useCallback(async () => {
    try {
      const all = await listDocuments()
      // A dataset's "supporting documents" are the ones actually in scope
      // for its /analyze retrieval: docs scoped to this dataset, plus
      // general (unscoped) docs — mirrors retrieval_service.py exactly.
      setDocuments(all.filter((d) => d.datasetId === state.fileId || d.datasetId === null))
    } catch (err) {
      setError(normalizeError(err, 'Failed to load documents.').message)
    } finally {
      setLoading(false)
    }
  }, [state.fileId])

  useEffect(() => {
    loadDocuments()
  }, [loadDocuments])

  // Poll any still-pending document until it resolves to ready/failed.
  useEffect(() => {
    const pending = documents.filter((d) => d.status === 'pending' || d.status === 'processing')
    if (pending.length === 0) return

    const interval = setInterval(async () => {
      const updates = await Promise.all(
        pending.map(async (doc) => {
          try {
            return await getDocumentStatus(doc.id)
          } catch {
            return null
          }
        })
      )
      setDocuments((prev) =>
        prev.map((doc) => {
          const update = updates.find((u) => u && u.id === doc.id)
          return update ? { ...doc, status: update.status, chunkCount: update.chunkCount } : doc
        })
      )
    }, POLL_INTERVAL_MS)

    return () => clearInterval(interval)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [documents])

  const handleFile = async (file: File) => {
    setError(null)
    const validationError = validateFileClientSide(file)
    if (validationError) {
      setError(validationError)
      return
    }

    setUploading(true)
    try {
      const doc = await uploadDocument(file, state.fileId)
      setDocuments((prev) => [doc, ...prev])
    } catch (err) {
      setError(normalizeError(err, 'Failed to upload document. Please try again.').message)
    } finally {
      setUploading(false)
      if (fileInputRef.current) {
        fileInputRef.current.value = ''
      }
    }
  }

  const handleInputChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (file) handleFile(file)
  }

  const handleDrop = (event: React.DragEvent<HTMLLabelElement>) => {
    event.preventDefault()
    setIsDragging(false)
    const file = event.dataTransfer.files?.[0]
    if (file) handleFile(file)
  }

  const handleDelete = async (documentId: string) => {
    try {
      await deleteDocument(documentId)
      setDocuments((prev) => prev.filter((d) => d.id !== documentId))
    } catch (err) {
      setError(normalizeError(err, 'Failed to delete document.').message)
    }
  }

  return (
    <Box sx={{ flex: 1, overflowY: 'auto', px: { xs: 2, md: 4 }, py: 3 }}>
      <Box sx={{ maxWidth: 720, mx: 'auto' }}>
        <Typography variant="subtitle1" fontWeight={700} sx={{ mb: 0.5 }}>
          Supporting documents
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Upload PDFs, text, or Markdown files with background context — Orion will pull relevant excerpts into its
          answers about this dataset and cite them.
        </Typography>

        <Paper
          variant="outlined"
          component="label"
          onDrop={handleDrop}
          onDragOver={(e) => {
            e.preventDefault()
            setIsDragging(true)
          }}
          onDragLeave={() => setIsDragging(false)}
          sx={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 0.75,
            textAlign: 'center',
            px: 3,
            py: 3.5,
            borderRadius: 3,
            borderStyle: 'dashed',
            borderWidth: 2,
            borderColor: isDragging ? 'primary.main' : 'divider',
            bgcolor: isDragging ? 'action.hover' : 'background.paper',
            cursor: uploading ? 'default' : 'pointer',
            transition: 'border-color .15s ease, background-color .15s ease',
            '&:hover': uploading ? undefined : { borderColor: 'primary.main', bgcolor: 'action.hover' },
          }}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.txt,.md"
            onChange={handleInputChange}
            disabled={uploading}
            style={{ display: 'none' }}
          />
          {uploading ? (
            <CircularProgress size={28} />
          ) : (
            <UploadFileOutlinedIcon sx={{ fontSize: 28, color: 'text.secondary' }} />
          )}
          <Typography variant="body2" fontWeight={600}>
            {uploading ? 'Uploading…' : 'Click to upload or drag and drop'}
          </Typography>
          <Typography variant="caption" color="text.secondary">
            PDF, TXT, or Markdown — up to 20 MB
          </Typography>
        </Paper>

        {error && (
          <Alert severity="error" sx={{ mt: 2 }} onClose={() => setError(null)}>
            {error}
          </Alert>
        )}

        {!loading && documents.length === 0 && (
          <Typography variant="body2" color="text.secondary" sx={{ mt: 3, textAlign: 'center' }}>
            No supporting documents yet.
          </Typography>
        )}

        {documents.length > 0 && (
          <List sx={{ mt: 2 }}>
            {documents.map((doc) => (
              <ListItem
                key={doc.id}
                disablePadding
                sx={{
                  mb: 1,
                  px: 1.5,
                  py: 1,
                  border: '1px solid',
                  borderColor: 'divider',
                  borderRadius: 2,
                }}
                secondaryAction={
                  <IconButton edge="end" size="small" onClick={() => handleDelete(doc.id)} aria-label="Delete document">
                    <DeleteOutlineIcon fontSize="small" />
                  </IconButton>
                }
              >
                <ListItemIcon sx={{ minWidth: 36 }}>{docTypeIcon(doc.docType)}</ListItemIcon>
                <ListItemText
                  primary={
                    <Stack direction="row" spacing={1} alignItems="center">
                      <Typography variant="body2" noWrap sx={{ maxWidth: 320 }}>
                        {doc.filename}
                      </Typography>
                      {doc.datasetId === null && <Chip label="General" size="small" variant="outlined" />}
                    </Stack>
                  }
                  secondary={
                    doc.status === 'ready'
                      ? `${doc.chunkCount} chunk${doc.chunkCount === 1 ? '' : 's'}`
                      : doc.status === 'failed'
                        ? 'Processing failed'
                        : 'Processing…'
                  }
                />
                <Box sx={{ mr: 5, display: 'flex', alignItems: 'center' }}>
                  <StatusIndicator status={doc.status} />
                </Box>
              </ListItem>
            ))}
          </List>
        )}
      </Box>
    </Box>
  )
}
