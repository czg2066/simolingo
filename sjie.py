# if you need to import additional packages or classes, please import here.
import math
from collections import Counter
from typing import List, Tuple

def history_search(
    corpus: List[str],
    K: int,
    queries: List[Tuple[int, str]]
) -> str:
    # please finish the function body here.
    N = len(corpus)

    # 1. Pre-computation
    # 1a. Tokenize corpus and calculate term frequencies (TF) for each document
    corpus_tf = [Counter(doc.split()) for doc in corpus]

    # 1b. Calculate document frequency (N(x)) for each word
    doc_freq = Counter()
    for tf_map in corpus_tf:
        for word in tf_map.keys():
            doc_freq[word] += 1

    # 1c. Calculate Inverse Document Frequency (IDF) for each word
    idf_scores = {}
    for word, freq in doc_freq.items():
        idf_scores[word] = math.log((N + 1) / (freq + 1))
    
    # IDF for words that are in a query but not in the entire corpus
    idf_for_unseen_word = math.log(N + 1)

    # 1d. Pre-calculate unweighted document vectors (as dicts) and their norms
    doc_vectors = []
    doc_norms = []
    for tf_map in corpus_tf:
        vec = {}
        norm_sq = 0
        for word, tf in tf_map.items():
            # word must be in idf_scores
            idf = idf_scores[word]
            val = tf * idf
            vec[word] = val
            norm_sq += val * val
        doc_vectors.append(vec)
        doc_norms.append(math.sqrt(norm_sq))

    # 2. Process each query
    results = []
    for t, q_str in queries:
        q_words = q_str.split()
        if not q_words:
            results.append("-1")
            continue

        # 2a. Calculate query vector and its norm
        q_tf = Counter(q_words)
        q_vec = {}
        q_norm_sq = 0
        for word, tf in q_tf.items():
            idf = idf_scores.get(word, idf_for_unseen_word)
            val = tf * idf
            q_vec[word] = val
            q_norm_sq += val * val
        q_norm = math.sqrt(q_norm_sq)

        # Handle query with zero norm (e.g., all words have 0 IDF, though unlikely)
        if q_norm < 1e-9:
            results.append("-1")
            continue

        best_sim = -1.0
        best_m = -1

        # 2b. Define historical window
        start_m = max(0, t - K + 1)
        end_m = t

        # 2c. Iterate through documents in the window
        for m in range(start_m, end_m + 1):
            doc_vec = doc_vectors[m]
            doc_norm = doc_norms[m]

            # Skip empty or zero-norm documents
            if doc_norm < 1e-9:
                continue

            # Calculate dot product between query and unweighted doc vector
            dot_product = 0
            # Iterate over the smaller set of keys for efficiency
            if len(q_vec) < len(doc_vec):
                for word, q_val in q_vec.items():
                    dot_product += q_val * doc_vec.get(word, 0)
            else:
                for word, d_val in doc_vec.items():
                    dot_product += d_val * q_vec.get(word, 0)

            sim = dot_product / (q_norm * doc_norm)

            if sim > best_sim:
                best_sim = sim
                best_m = m
        
        # 2d. Determine final result for the query
        if best_sim >= 0.6:
            results.append(str(best_m))
        else:
            results.append("-1")

    return " ".join(results)


if __name__ == "__main__":
    # please define the python3 input here. For example: line = input()
    try:
        N_str = input()
        if not N_str:
             # Handle empty input case if necessary
             print("")
        else:
            N = int(N_str)
            corpus = [input() for _ in range(N)]
            K = int(input())
            P = int(input())
            queries = []
            for _ in range(P):
                line = input().split()
                t = int(line[0])
                q = " ".join(line[1:])
                queries.append((t, q))
            
            # please define the python3 output here. For example: print().
            print(history_search(corpus, K, queries))
    except (IOError, ValueError):
        # Gracefully handle potential input errors in a real scenario
        pass

